//! 自包含 bash 安装器生成。
//! 格式：stub 脚本（GUARD 段可裁剪）+ 屏障行 `XCUR_EXIT_BARRIER=1; exit 0  # payload-barrier`
//! + 归档载荷。与 Python 版字节级口径一致：
//! * MARKER="XCUR_PAYLOAD_BELOW" 行 → 改写为 MARKER_LITERAL=XCUR_PAYLOAD_BELOW
//! * GUARD_BEGIN…GUARD_END 段 → 按平台替换为 ":"
//! * payload_offset = 最后一个以 XCUR_EXIT_BARRIER= 开头的行的下一字节
//! * chmod 0o755、bash -n 自检（STUB_SYNTAX_OK）

use std::io::{Read, Write};
use std::path::Path;

use crate::archive_formats::{self, Fmt};
use crate::errors;
use crate::progress;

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

struct Counting<W: Write> { w: W, n: u64 }
impl<W: Write> Write for Counting<W> {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> { let k = self.w.write(buf)?; self.n += k as u64; Ok(k) }
    fn flush(&mut self) -> std::io::Result<()> { self.w.flush() }
}

/// 把主题目录流式打包为指定格式，写入 writer，返回字节数。
pub fn stream_archive<W: Write>(fmt: &Fmt, src_dir: &Path, w: W, level: Option<i32>) -> std::io::Result<u64> {
    let mut c = Counting { w, n: 0 };
    match fmt.kind {
        archive_formats::Kind::Tar => {
            write_tar(fmt, src_dir, &mut c, level)?;
        }
        archive_formats::Kind::Zip => {
            let opts = zip::write::FileOptions::<()>::default().compression_method(zip::CompressionMethod::Deflated);
            let mut z = zip::ZipWriter::new(&mut c);
            for (rel, abs, is_dir) in walk(src_dir)? {
                let name = rel.to_string_lossy().replace('\\', "/");
                if is_dir {
                    z.add_directory(format!("{}/", name), opts)?;
                } else {
                    z.start_file(name, opts)?;
                    let b = std::fs::read(&abs)?;
                    z.write_all(&b)?;
                }
            }
            z.finish()?;
        }
        _ => return Err(std::io::Error::other(format!("格式 {} 不支持流式写出", fmt.name))),
    }
    c.w.flush()?;
    Ok(c.n)
}

/// 以 root 为归档根，仅打包 root/sub 下的条目（顶层目录名 = sub）。
pub fn stream_archive_rooted(fmt: &Fmt, root: &Path, sub: &str, w: impl Write, level: Option<i32>) -> std::io::Result<u64> {
    use tar::{Builder, Header};
    struct E { rel: String, abs: std::path::PathBuf, dir: bool, link: bool }
    fn walk2(root: &std::path::Path, sub: &str) -> std::io::Result<Vec<E>> {
        let base = root.join(sub);
        let mut out = Vec::new();
        let mut stack = vec![base.clone()];
        while let Some(d) = stack.pop() {
            let mut rd = std::fs::read_dir(&d)?;
            while let Some(e) = rd.next() {
                let e = e?;
                let p = e.path();
                let ft = e.file_type()?;
                let rel = p.strip_prefix(root).unwrap_or(&p).to_string_lossy().replace('\\', "/");
                if ft.is_dir() { out.push(E { rel, abs: p.clone(), dir: true, link: false }); stack.push(p); }
                else { out.push(E { rel, abs: p, dir: false, link: ft.is_symlink() }); }
            }
        }
        out.sort_by(|a, b| a.rel.cmp(&b.rel));
        Ok(out)
    }
    let entries = walk2(root, sub)?;
    let mut c = Counting { w, n: 0 };
    match fmt.kind {
        archive_formats::Kind::Tar => {
            let mk = |b: &mut Builder<_>, e: &E| -> std::io::Result<()> {
                let meta = std::fs::metadata(&e.abs)?;
                if e.dir { return b.append_dir(&e.rel, &e.abs); }
                if e.link {
                    #[cfg(unix)]
                    {
                        let t = std::fs::read_link(&e.abs)?;
                        let mut h = Header::new_gnu();
                        h.set_link_name(&t)?;
                        h.set_entry_type(tar::EntryType::Symlink);
                        h.set_mode(0o777); h.set_size(0); h.set_cksum();
                        return b.append(&h, std::io::empty());
                    }
                    #[cfg(not(unix))] { let _ = (b, meta); }
                    return Ok(());
                }
                let mut h = Header::new_ustar();
                h.set_path(&e.rel)?;
                #[cfg(unix)] h.set_mode(meta.permissions().mode() & 0o7777);
                #[cfg(not(unix))] h.set_mode(0o644);
                h.set_mtime(filetime_mtime(&meta));
                h.set_size(meta.len());
                h.set_entry_type(tar::EntryType::Regular);
                h.set_cksum();
                b.append(&h, std::fs::File::open(&e.abs)?)
            };
            macro_rules! finisher { ($enc:expr) => {{
                let mut b = Builder::new(&mut $enc);
                for e in &entries { mk(&mut b, e)?; }
                b.finish()?;
                $enc.finish().map(|_| ())
            }}; }
            match fmt.comp {
                archive_formats::TarComp::None => { let mut b = Builder::new(&mut c); for e in &entries { mk(&mut b, e)?; } b.finish()?; }
                archive_formats::TarComp::Gz => { let mut e = flate2::write::GzEncoder::new(&mut c, level_encoder(level)); finisher!(e)?; }
                archive_formats::TarComp::Bz2 => { let mut e = bzip2::write::BzEncoder::new(&mut c, level_bz(level)); finisher!(e)?; }
                archive_formats::TarComp::Xz => { let mut e = xz2::write::XzEncoder::new(&mut c, level.unwrap_or(6).clamp(0,9)); finisher!(e)?; }
                archive_formats::TarComp::Zst => {
                    let mut e = zstd::stream::write::Encoder::new(&mut c, level.unwrap_or(3)).unwrap();
                    e.auto_finish()?;
                    let mut b = Builder::new(&mut e);
                    for e2 in &entries { mk(&mut b, e2)?; }
                    b.finish()?;
                }
            }
        }
        archive_formats::Kind::Zip => {
            let opts = zip::write::FileOptions::<()>::default().compression_method(zip::CompressionMethod::Deflated);
            let mut z = zip::ZipWriter::new(&mut c);
            for e in &entries {
                if e.dir { z.add_directory(format!("{}/", e.rel), opts)?; }
                else { z.start_file(&e.rel, opts)?; z.write_all(&std::fs::read(&e.abs)?)?; }
            }
            z.finish()?;
        }
        _ => return Err(std::io::Error::other(format!("格式 {} 不支持流式写出", fmt.name))),
    }
    c.w.flush()?;
    Ok(c.n)
}

fn write_tar(fmt: &Fmt, src_dir: &Path, w: &mut dyn Write, level: Option<i32>) -> std::io::Result<()> {
    use tar::{Builder, Header};
    let mk = |builder: &mut Builder<_>, rel: &Path, abs: &Path| -> std::io::Result<()> {
        let meta = std::fs::metadata(abs)?;
        if meta.is_dir() {
            builder.append_dir(rel, abs)?;
            return Ok(());
        }
        if meta.file_type().is_symlink() {
            #[cfg(unix)]
            {
                let target = std::fs::read_link(abs)?;
                let mut h = Header::new_gnu();
                h.set_link_name(&target)?;
                h.set_entry_type(tar::EntryType::Symlink);
                h.set_mode(0o777);
                h.set_size(0);
                h.set_cksum();
                builder.append(&h, std::io::empty())?;
            }
            return Ok(());
        }
        let mut h = Header::new_ustar();
        h.set_path(rel)?;
        h.set_mode(meta.permissions().mode() & 0o7777);
        h.set_mtime(filetime_mtime(&meta));
        h.set_size(meta.len());
        h.set_entry_type(tar::EntryType::Regular);
        h.set_cksum();
        builder.append(&h, std::fs::File::open(abs)?)?;
        Ok(())
    };
    let entries = walk(src_dir)?;
    match fmt.comp {
        archive_formats::TarComp::None => {
            let mut b = Builder::new(w);
            for (rel, abs, _) in &entries { mk(&mut b, rel, abs)?; }
            b.finish()
        }
        archive_formats::TarComp::Gz => {
            let mut enc = flate2::write::GzEncoder::new(w, level_encoder(level));
            let mut b = Builder::new(&mut enc);
            for (rel, abs, _) in &entries { mk(&mut b, rel, abs)?; }
            b.finish()?;
            enc.finish().map(|_| ())
        }
        archive_formats::TarComp::Bz2 => {
            let mut enc = bzip2::write::BzEncoder::new(w, level_bz(level));
            let mut b = Builder::new(&mut enc);
            for (rel, abs, _) in &entries { mk(&mut b, rel, abs)?; }
            b.finish()?;
            enc.finish().map(|_| ())
        }
        archive_formats::TarComp::Xz => {
            let mut enc = xz2::write::XzEncoder::new(w, level.unwrap_or(6).clamp(0, 9));
            let mut b = Builder::new(&mut enc);
            for (rel, abs, _) in &entries { mk(&mut b, rel, abs)?; }
            b.finish()?;
            enc.finish().map(|_| ())
        }
        archive_formats::TarComp::Zst => {
            let mut enc = zstd::stream::write::Encoder::new(w, level.unwrap_or(3)).ok().and_then(|e| e.auto_finish().ok());
            let mut b = Builder::new(enc.as_mut().unwrap());
            for (rel, abs, _) in &entries { mk(&mut b, rel, abs)?; }
            b.finish()?;
            Ok(())
        }
    }
}

fn level_encoder(level: Option<i32>) -> flate2::Compression {
    use flate2::Compression;
    match level {
        Some(l) if (0..=9).contains(&l) => Compression::new(l as u32),
        _ => Compression::default(),
    }
}
fn level_bz(level: Option<i32>) -> bzip2::Compression {
    use bzip2::Compression;
    match level {
        Some(l) if (1..=9).contains(&l) => Compression::new(l as u32),
        _ => Compression::default(),
    }
}

#[cfg(unix)]
fn filetime_mtime(m: &std::fs::Metadata) -> u64 {
    m.modified()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0)
}
#[cfg(not(unix))]
fn filetime_mtime(_m: &std::fs::Metadata) -> u64 { 0 }

fn walk(root: &Path) -> std::io::Result<Vec<(std::path::PathBuf, std::path::PathBuf, bool)>> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(d) = stack.pop() {
        let mut rd = std::fs::read_dir(&d)?;
        while let Some(e) = rd.next() {
            let e = e?;
            let p = e.path();
            let ft = e.file_type()?;
            let rel = p.strip_prefix(root).unwrap_or(&p).to_path_buf();
            if ft.is_dir() {
                out.push((rel.clone(), p.clone(), true));
                stack.push(p);
            } else if ft.is_file() || ft.is_symlink() {
                out.push((rel, p, false));
            }
        }
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(out)
}

/// 生成自包含安装器。返回 (写出字节数, sha256)。
pub fn generate(
    src: &str,
    out: &str,
    layout: super::Layout,
    comp: bool,
    sys_dir: &str,
    pfmt: &str,
    level: Option<i32>,
) -> (u64, String) {
    let _ = layout;
    let src_dir = crate::meta::resolve_input_meta(src);
    let theme_name = src_dir.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    validate_or_die(&src_dir, &theme_name);
    let fmt = archive_formats::get(pfmt).unwrap_or_else(|| errors::die(&format!("不支持的归档格式: {pfmt}"), 2));
    if !archive_formats::stream_accepts(fmt) {
        errors::die(&format!("格式 {} 不能流式写入安装器载荷", fmt.name), 2);
    }
    let stub = build_stub(fmt, true);
    self_check(&stub).unwrap_or_else(|e| errors::die(&e, 2));

    // 先写临时载荷，计算 sha256，再拼接输出
    let tmp = std::env::temp_dir().join(format!("xcur_payload_{}", std::process::id()));
    let _ = std::fs::remove_file(&tmp);
    let payload_len: u64;
    {
        let mut f = std::fs::File::create(&tmp).unwrap_or_else(|e| errors::die(&format!("创建临时载荷失败: {e}"), 1));
        let real_fmt = if comp { fmt } else { archive_formats::get("tar").unwrap() };
        let _ = &layout;
        payload_len = stream_archive(real_fmt, &src_dir, &mut f, level).unwrap_or_else(|e| errors::die(&format!("打包失败: {e}"), 1));
    }
    let sha = sha256_file(&tmp);
    let _ = sys_dir;

    let out_path = crate::meta::parse_output_meta(out);
    let mut out_f = match &out_path {
        crate::meta::OutputTarget::Path(p) => {
            if let Some(parent) = p.parent() { let _ = std::fs::create_dir_all(parent); }
            std::fs::File::create(p).unwrap_or_else(|e| errors::die(&format!("打开输出失败: {e}"), 2))
        }
        _ => errors::die("generate 的 -o 仅接受路径（@fd:N 请用 --install 流程）", 2),
    };
    out_f.write_all(stub.as_bytes());
    out_f.write_all(format!("XCUR_GEN_NAME={theme_name}\nXCUR_GEN_FORMAT={}\nXCUR_GEN_TAR_FLAG={}\nXCUR_GEN_SHA256={sha}\n", fmt.name, fmt.tar_flag).as_bytes());
    out_f.write_all(b"XCUR_EXIT_BARRIER=1; exit 0  # payload-barrier\n").ok();
    {
        let mut pf = std::fs::File::open(&tmp).unwrap();
        std::io::copy(&mut pf, &mut out_f).ok();
    }
    let _ = std::fs::remove_file(&tmp);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(out, std::fs::Permissions::from_mode(0o755));
    }
    // bash -n 自检
    let chk = std::process::Command::new("bash").arg("-n").arg(out).output();
    match chk {
        Ok(o) if o.status.success() => progress::eprint(&format!("{}STUB_SYNTAX_OK{}", progress::C_GREEN, progress::C_RESET)),
        _ => progress::eprint(&format!("{}警告：bash -n 不可用或未通过{}", progress::C_YELLOW, progress::C_RESET)),
    }
    progress::emit_json(&serde_json::json!({"event":"result","out":out,"payload_bytes":payload_len,"sha256":sha}));
    (payload_len, sha)
}

fn validate_or_die(dir: &Path, name: &str) {
    if let Err(e) = super::validate_theme(dir) {
        errors::die(&format!("主题校验失败（{name}）：{e}"), 1);
    }
}
