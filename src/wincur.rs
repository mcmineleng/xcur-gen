//! Windows 光标包（.cur/.ani、install.inf）转换。
//! 本 crate 不内置 win2xcur：优先调用外部 `win2xcurtheme` / `win2xcur` 命令；
//! 内置 ar/cpio/7z 魔数嗅探与 ar 解析（与 Python 版 _ar_extract 规则一致）。

use std::path::{Path, PathBuf};

use crate::archive_formats::ARCHIVE_SUFFIXES;
use crate::errors;
use crate::progress;

pub const INF_CANDIDATES: &[&str] = &["install.inf", "installer.inf", "inst.inf"];
pub const META_FILES: &[&str] = &["index.theme", "cursor.theme", "README", "metadata.json"];

pub fn strip_archive_suffixes(s: &str) -> String {
    let mut low = s.to_lowercase();
    let mut out = s.to_string();
    loop {
        let mut hit = false;
        for e in ARCHIVE_SUFFIXES {
            if low.ends_with(e) {
                out.truncate(out.len() - e.len());
                low.truncate(low.len() - e.len());
                hit = true;
                break;
            }
        }
        if !hit { break; }
    }
    out.trim_matches('.').to_string()
}

pub fn theme_name_from_index(dir: &Path) -> Option<String> {
    let p = dir.join("index.theme");
    if !p.is_file() { return None; }
    let s = std::fs::read_to_string(&p).ok()?;
    let mut in_section = false;
    for line in s.lines() {
        let t = line.trim();
        if t.starts_with('[') { in_section = t == "[Icon Theme]"; }
        else if in_section && t.to_ascii_lowercase().starts_with("name=") {
            let v = t[t.find('=').unwrap() + 1..].trim();
            if !v.is_empty() && v != "default" { return Some(v.to_string()); }
        }
    }
    None
}

pub fn count_cursor_entries(dir: &Path) -> usize {
    let mut n = 0;
    let mut stack = vec![dir.to_path_buf()];
    while let Some(d) = stack.pop() {
        let rd = match std::fs::read_dir(&d) { Ok(r) => r, Err(_) => continue };
        for e in rd.flatten() {
            let p = e.path();
            let ft = e.file_type().ok();
            if ft.as_ref().map(|t| t.is_dir()).unwrap_or(false) { stack.push(p); }
            else if ft.as_ref().map(|t| t.is_file()).unwrap_or(false) {
                let name = p.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
                if !META_FILES.contains(&name.as_str()) { n += 1; }
            }
        }
    }
    n
}

pub fn find_inf_dir(root: &Path) -> Result<(PathBuf, PathBuf), String> {
    for c in INF_CANDIDATES {
        let p = root.join(c);
        if p.is_file() { return Ok((root.to_path_buf(), p)); }
    }
    let subs: Vec<PathBuf> = std::fs::read_dir(root)
        .into_iter().flatten().flatten()
        .filter(|e| e.path().is_dir())
        .map(|e| e.path())
        .collect();
    if subs.len() == 1 {
        let only = &subs[0];
        for c in INF_CANDIDATES {
            let p = only.join(c);
            if p.is_file() { return Ok((only.clone(), p)); }
        }
        let infs: Vec<PathBuf> = std::fs::read_dir(only).into_iter().flatten().flatten()
            .map(|e| e.path())
            .filter(|p| p.is_file() && p.extension().map(|x| x.to_ascii_lowercase() == "inf").unwrap_or(false))
            .collect();
        if infs.len() == 1 { return Ok((only.clone(), infs[0].clone())); }
        if infs.len() > 1 { return Err("多个 .inf 文件，无法确定安装描述符".into()); }
    }
    Err("未找到 install.inf".into())
}

pub fn write_index_theme(theme_dir: &Path, name: &str) {
    let p = theme_dir.join("index.theme");
    if p.is_file() {
        if let Ok(s) = std::fs::read_to_string(&p) {
            if s.contains("[Icon Theme]") { return; }
        }
    }
    let s = format!("[Icon Theme]\nName={name}\nComment=Converted by xcur-gen\nInherits=Adwaita\nHidden=true\n");
    let _ = std::fs::write(&p, s);
}

fn extra_args() -> Vec<String> {
    let mut v = Vec::new();
    if let Ok(s) = std::env::var("XCUR_GEN_WIN2XCUR_SCALE") {
        if !s.trim().is_empty() { v.push("--scale".into()); v.push(s); }
    }
    if let Ok(s) = std::env::var("XCUR_GEN_WIN2XCUR_SHADOW") {
        if ["1", "true", "yes"].contains(&s.trim().to_ascii_lowercase().as_str()) { v.push("-s".into()); }
    }
    v
}

fn run_cmd(bin: &str, args: &[String]) -> Result<(), String> {
    let out = std::process::Command::new(bin).args(args)
        .stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::piped())
        .output().map_err(|e| format!("执行 {bin} 失败: {e}"))?;
    if out.status.success() { Ok(()) } else {
        Err(format!("{bin} 退出码 {:?}: {}", out.status.code(), String::from_utf8_lossy(&out.stderr)))
    }
}

pub fn convert_wincur_to_theme(pack: &str, name: &str, _install_path: Option<&str>) -> Result<String, String> {
    let src = crate::meta::resolve_input_meta(pack);
    let tmp = std::env::temp_dir().join(format!("wincur_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp);
    std::fs::create_dir_all(&tmp).map_err(|e| e.to_string())?;
    errors::register_cleanup_dir(tmp.to_string_lossy().into_owned());
    unpack_any(&src, &tmp)?;
    let out = std::env::temp_dir().join(format!("xcur_named_{name}"));
    let _ = std::fs::remove_dir_all(&out);
    std::fs::create_dir_all(out.join(name)).map_err(|e| e.to_string())?;
    let theme_out = out.join(name);
    let extra = extra_args();
    let mut ok = false;
    if let Ok((inf_dir, inf)) = find_inf_dir(&tmp) {
        let mut args = vec![inf.to_string_lossy().into_owned(), "-o".into(), theme_out.to_string_lossy().into_owned()];
        args.extend(extra.clone());
        progress::emit_json(&serde_json::json!({"event":"wincur_inf","inf":inf.to_string_lossy()}));
        if run_cmd("win2xcurtheme", &args).is_ok() || run_cmd("win2xcur", &args).is_ok() { ok = true; }
        let _ = inf_dir;
    }
    if !ok {
        let cur: Vec<PathBuf> = walk_files(&tmp).into_iter().filter(|p| {
            let e = p.extension().map(|x| x.to_ascii_lowercase()).unwrap_or_default();
            e == "cur" || e == "ani"
        }).collect();
        if !cur.is_empty() {
            let mut args = cur.into_iter().map(|p| p.to_string_lossy().into_owned()).collect::<Vec<_>>();
            args.push("-o".into()); args.push(theme_out.to_string_lossy().into_owned());
            args.extend(extra);
            if run_cmd("win2xcur", &args).is_ok() { ok = true; }
        }
    }
    if !ok { return Err("未找到 win2xcur/win2xcurtheme 命令，或转换失败（pip install win2xcur）".into()); }
    let n = count_cursor_entries(&theme_out);
    if n == 0 { return Err("转换结果为空".into()); }
    write_index_theme(&theme_out, name);
    progress::emit_json(&serde_json::json!({"event":"wincur_converted","name":name,"entries":n}));
    Ok(out.to_string_lossy().into_owned())
}

fn walk_files(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut stack = vec![dir.to_path_buf()];
    while let Some(d) = stack.pop() {
        let rd = match std::fs::read_dir(&d) { Ok(r) => r, Err(_) => continue };
        for e in rd.flatten() {
            let p = e.path();
            let ft = e.file_type().ok();
            if ft.as_ref().map(|t| t.is_dir()).unwrap_or(false) { stack.push(p); }
            else { out.push(p); }
        }
    }
    out
}

pub fn unpack_any(src: &Path, dst: &Path) -> Result<(), String> {
    let b = std::fs::read(src).map_err(|e| e.to_string())?;
    if b.len() >= 4 && b[0..4] == [0x50, 0x4b, 0x03, 0x04] {
        let f = std::fs::File::open(src).map_err(|e| e.to_string())?;
        let mut z = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
        z.extract(dst).map_err(|e| e.to_string())?;
        return Ok(());
    }
    if is_tar(&b) || b.len() < 4 {
        let f = std::fs::File::open(src).map_err(|e| e.to_string())?;
        let mut a = tar::Archive::new(f);
        if a.unpack(dst).is_ok() { return Ok(()); }
    }
    if b.len() >= 8 && b[0..8] == *b"!<arch>\n" { return unpack_ar(&b, dst); }
    if b.len() >= 6 && (b[0..6] == *b"070701" || b[0..6] == *b"070702" || b[0..6] == *b"070707") {
        return run_cmd_out("cpio", &["-idmu".into()], dst, &b);
    }
    if b.len() >= 6 && b[0..6] == [0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c] {
        for bin in ["7z", "7za"] {
            if run_cmd(bin, &["x".into(), src.to_string_lossy().into_owned(), format!("-o{}", dst.display())]).is_ok() {
                return Ok(());
            }
        }
        return Err("需要 7z/7za 或 py7zr 才能解包 7z".into());
    }
    Err("无法识别的归档格式".into())
}

fn is_tar(b: &[u8]) -> bool {
    b.len() > 262 && b[257..262] == *b"ustar"
}

fn run_cmd_out(bin: &str, args: &[String], cwd: &Path, stdin: &[u8]) -> Result<(), String> {
    use std::io::Write;
    let mut c = std::process::Command::new(bin).args(args).current_dir(cwd)
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::piped())
        .spawn().map_err(|e| format!("执行 {bin} 失败: {e}"))?;
    if let Some(mut s) = c.stdin.take() { let _ = s.write_all(stdin); }
    let o = c.wait_with_output().map_err(|e| e.to_string())?;
    if o.status.success() { Ok(()) } else { Err(format!("{bin} 失败: {}", String::from_utf8_lossy(&o.stderr))) }
}

/// 内置 ar 解析：60 字节头、#1/ 长名、跳过 `/`、`__.SYMDEF`、奇数长度对齐。
fn unpack_ar(b: &[u8], dst: &Path) -> Result<(), String> {
    let mut p = 8usize;
    let mut long_name: Option<String> = None;
    while p + 60 <= b.len() {
        let name_raw = &b[p..p + 16];
        let name_s = String::from_utf8_lossy(name_raw).trim().trim_end_matches('/').to_string();
        let size = parse_ar_num(&b[p + 48..p + 58]).ok_or("ar 头损坏")? as usize;
        let data = p + 60;
        let end = data.checked_add(size).ok_or("ar 成员越界")?;
        if end > b.len() { return Err("ar 成员越界".into()); }
        let name = if let Some(ln) = long_name.take() { ln } else { name_s.clone() };
        if name.starts_with("#1/") {
            let raw = &b[data..data + size.min(32)];
            let nm = String::from_utf8_lossy(raw).trim_matches('\0').trim().to_string();
            let off = nm.len() + 1;
            long_name = Some(nm);
            p = data + off;
            if p % 2 == 1 { p += 1; }
            continue;
        }
        if name == "/" || name == "__.SYMDEF" || name == "__.SYMDEF_SORTED" || name.is_empty() {
            p = end + if size % 2 == 1 { 1 } else { 0 };
            continue;
        }
        let fp = dst.join(&name);
        if let Some(par) = fp.parent() { let _ = std::fs::create_dir_all(par); }
        std::fs::write(&fp, &b[data..end]).map_err(|e| e.to_string())?;
        p = end + if size % 2 == 1 { 1 } else { 0 };
    }
    Ok(())
}

fn parse_ar_num(s: &[u8]) -> Option<u64> {
    let t = String::from_utf8_lossy(s).trim().to_string();
    if t.is_empty() { return Some(0); }
    u64::from_str_radix(&t, 10).ok()
}
