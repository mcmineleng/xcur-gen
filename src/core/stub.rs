//! 自包含 bash 安装器生成。
//! 格式：stub 脚本（GUARD 段可裁剪）+ 屏障行 `XCUR_EXIT_BARRIER=1; exit 0  # payload-barrier`
//! + 归档载荷。与 Python 版字节级口径一致：
//! * MARKER="XCUR_PAYLOAD_BELOW" 行 → 改写为 MARKER_LITERAL=XCUR_PAYLOAD_BELOW
//! * GUARD_BEGIN…GUARD_END 段 → 按平台替换为 ":"
//! * payload_offset = 最后一个以 XCUR_EXIT_BARRIER= 开头的行的下一字节
//! * chmod 0o755、bash -n 自检（STUB_SYNTAX_OK）

use std::io::{Read, Write};
use std::path::Path;

use crate::archive_formats::{self, Fmt, TarComp};

pub const SYSTEM_ICONS_DIR: &str = "/usr/local/share/icons";
pub const MARKER: &str = "XCUR_PAYLOAD_BELOW";
const STUB_TEMPLATE: &str = include_str!("stub.sh");

pub fn sha256_file(p: &Path) -> String {
    use sha2::{Digest, Sha256};
    let mut f = match std::fs::File::open(p) {
        Ok(f) => f,
        Err(_) => return String::new(),
    };
    let mut h = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        match f.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => h.update(&buf[..n]),
            Err(_) => return String::new(),
        }
    }
    format!("{:x}", h.finalize())
}

/// 生成 stub 文本。platform_guard=false 时把 GUARD_BEGIN…GUARD_END 替换为 ":"。
pub fn build_stub(fmt: &Fmt, platform_guard: bool) -> String {
    let mut t = STUB_TEMPLATE.to_string();
    let marker_line = format!("MARKER=\"{MARKER}\"");
    let marker_new = format!("MARKER_LITERAL={MARKER}");
    if t.contains(&marker_line) {
        t = t.replacen(&marker_line, &marker_new, 1);
    }
    if !platform_guard {
        if let (Some(a), Some(b)) = (t.find("# ---- GUARD_BEGIN"), t.find("# ---- GUARD_END ----")) {
            let end = b + "# ---- GUARD_END ----".len();
            t.replace_range(a..end, ":");
        }
    }
    t = t.replace("${TAR_FLAG:-z}", &format!("${{TAR_FLAG:-{}}}", fmt.tar_flag));
    t
}

/// payload 起始偏移：最后一个以 XCUR_EXIT_BARRIER= 开头的行的下一字节。
pub fn payload_offset(script: &[u8]) -> Option<usize> {
    let mut off: Option<usize> = None;
    let mut pos = 0usize;
    for line in script.split(|b| *b == b'\n') {
        pos += line.len() + 1;
        if line.starts_with(b"XCUR_EXIT_BARRIER=") {
            off = Some(pos);
        }
    }
    off
}

pub fn self_check(stub_text: &str) -> Result<(), String> {
    if !stub_text.contains(&format!("MARKER_LITERAL={MARKER}")) {
        return Err("stub 缺少 MARKER_LITERAL 行".into());
    }
    if payload_offset(stub_text.as_bytes()).is_none() {
        return Err("stub 缺少屏障行 XCUR_EXIT_BARRIER=".into());
    }
    Ok(())
}

pub fn stub_kind(path: &Path) -> String {
    let Ok(mut f) = std::fs::File::open(path) else { return "unknown".into() };
    let mut head = [0u8; 4096];
    let n = f.read(&mut head).unwrap_or(0);
    let s = String::from_utf8_lossy(&head[..n]);
    if !s.contains("XCUR_EXIT_BARRIER=") {
        return "plain-script".into();
    }
    if s.contains("MARKER_LITERAL=XCUR_PAYLOAD_BELOW") {
        "xcur-gen-selfinstall".into()
    } else {
        "xcur-gen-installer".into()
    }
}

/// 写计数包装。ZipWriter 要求 `W: Write + Seek`，所以仅在底层可寻址时透传 Seek。
struct Counting<W> { w: W, n: u64 }

impl<W: Write> Write for Counting<W> {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> { let k = self.w.write(buf)?; self.n += k as u64; Ok(k) }
    fn flush(&mut self) -> std::io::Result<()> { self.w.flush() }
}

impl<W: Write + std::io::Seek> std::io::Seek for Counting<W> {
    fn seek(&mut self, pos: std::io::SeekFrom) -> std::io::Result<u64> { self.w.seek(pos) }
}

/// 待写入归档的条目（相对路径 + 绝对路径 + 类型）。
struct Ent { rel: String, abs: std::path::PathBuf, dir: bool, link: bool }

/// 收集 root 下 sub 子树的所有条目（目录在前，其余按相对路径排序）。
fn collect(root: &Path, sub: &str) -> std::io::Result<Vec<Ent>> {
    let base = root.join(sub);
    let mut out = Vec::new();
    let mut stack = vec![base.clone()];
    while let Some(d) = stack.pop() {
        let mut names: Vec<_> = std::fs::read_dir(&d)?.filter_map(|e| e.ok()).collect();
        names.sort_by_key(|e| e.file_name());
        for e in names {
            let p = e.path();
            let rel = p.strip_prefix(root).unwrap_or(&p).to_string_lossy().replace('\\', "/");
            let ft = e.file_type()?;
            if ft.is_symlink() {
                out.push(Ent { rel, abs: p, dir: false, link: true });
            } else if ft.is_dir() {
                out.push(Ent { rel: rel.trim_end_matches('/').to_string() + "/", abs: p.clone(), dir: true, link: false });
                stack.push(p);
            } else {
                out.push(Ent { rel, abs: p, dir: false, link: false });
            }
        }
    }
    Ok(out)
}

#[cfg(unix)]
fn file_mode(meta: &std::fs::Metadata) -> u32 {
    use std::os::unix::fs::PermissionsExt;
    meta.permissions().mode() & 0o7777
}
#[cfg(not(unix))]
fn file_mode(_meta: &std::fs::Metadata) -> u32 { 0o644 }

#[cfg(unix)]
fn file_mtime(meta: &std::fs::Metadata) -> u64 {
    use std::os::unix::fs::MetadataExt;
    meta.mtime().max(0) as u64
}
#[cfg(not(unix))]
fn file_mtime(meta: &std::fs::Metadata) -> u64 {
    meta.modified().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0)
}

fn gz_level(level: Option<i32>) -> flate2::Compression {
    flate2::Compression::new(level.unwrap_or(6).clamp(0, 9) as u32)
}
fn bz_level(level: Option<i32>) -> bzip2::Compression {
    bzip2::Compression::new((level.unwrap_or(6).clamp(1, 9)) as u32)
}

/// 把一条目追加进 tar builder（宏而非闭包：避免各压缩分支下 Builder 类型漂移）。
macro_rules! tar_push {
    ($b:expr, $e:expr) => {{
        let b = &mut $b;
        let e = $e;
        let meta = std::fs::metadata(&e.abs)?;
        if e.dir {
            b.append_dir(&e.rel, &e.abs)?;
        } else if e.link {
            #[cfg(unix)]
            {
                let target = std::fs::read_link(&e.abs)?;
                let mut h = tar::Header::new_gnu();
                h.set_link_name(&target)?;
                h.set_entry_type(tar::EntryType::Symlink);
                h.set_mode(0o777);
                h.set_size(0);
                h.set_cksum();
                b.append(&h, std::io::empty())?;
            }
            #[cfg(not(unix))]
            { let _ = &meta; }
        } else {
            let mut h = tar::Header::new_ustar();
            h.set_path(&e.rel.trim_end_matches('/'))?;
            h.set_mode(file_mode(&meta));
            h.set_mtime(file_mtime(&meta));
            h.set_size(meta.len());
            h.set_entry_type(tar::EntryType::Regular);
            h.set_cksum();
            b.append(&h, std::fs::File::open(&e.abs)?)?;
        }
        std::io::Result::Ok(())
    }};
}

/// 把 root/sub 子树流式打包为指定格式，写入 w，返回实际写出字节数。
pub fn stream_archive_rooted(fmt: &Fmt, root: &Path, sub: &str, w: impl Write + std::io::Seek, level: Option<i32>) -> std::io::Result<u64> {
    let entries = collect(root, sub)?;
    let mut c = Counting { w, n: 0u64 };
    match fmt.kind {
        archive_formats::Kind::Tar => match fmt.comp {
            TarComp::None => {
                let mut b = tar::Builder::new(&mut c);
                for e in &entries { tar_push!(b, e)?; }
                b.finish()?;
            }
            TarComp::Gz => {
                let mut enc = flate2::write::GzEncoder::new(&mut c, gz_level(level));
                { let mut b = tar::Builder::new(&mut enc); for e in &entries { tar_push!(b, e)?; } b.finish()?; }
                enc.finish()?;
            }
            TarComp::Bz2 => {
                let mut enc = bzip2::write::BzEncoder::new(&mut c, bz_level(level));
                { let mut b = tar::Builder::new(&mut enc); for e in &entries { tar_push!(b, e)?; } b.finish()?; }
                enc.finish()?;
            }
            TarComp::Xz => {
                let mut enc = xz2::write::XzEncoder::new(&mut c, level.unwrap_or(6).clamp(0, 9) as u32);
                { let mut b = tar::Builder::new(&mut enc); for e in &entries { tar_push!(b, e)?; } b.finish()?; }
                enc.finish()?;
            }
            TarComp::Zst => {
                let mut enc = zstd::stream::write::Encoder::new(&mut c, level.unwrap_or(3).clamp(1, 21))
                    .map_err(std::io::Error::other)?;
                { let mut b = tar::Builder::new(&mut enc); for e in &entries { tar_push!(b, e)?; } b.finish()?; }
                enc.finish()?;
            }
        },
        _ => {
            let opts = zip::write::FileOptions::<()>::default()
                .compression_level(level.or(Some(6)).map(|v| v.clamp(0, 9) as i64));
            let mut z = zip::ZipWriter::new(&mut c);
            for e in &entries {
                if e.dir {
                    z.add_directory(e.rel.trim_end_matches('/'), opts)?;
                } else if e.link {
                    #[cfg(unix)]
                    {
                        let target = std::fs::read_link(&e.abs)?;
                        z.add_symlink(&e.rel, &target.to_string_lossy(), opts)?;
                    }
                    #[cfg(not(unix))]
                    { let _ = (z, e); }
                } else {
                    z.start_file(&e.rel, opts)?;
                    z.write_all(&std::fs::read(&e.abs)?)?;
                }
            }
            z.finish()?;
        }
    }
    c.w.flush()?;
    Ok(c.n)
}
