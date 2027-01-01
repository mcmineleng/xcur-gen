//! core：安装器生成（generate）、直接安装（python_install）、打包（package_theme）、
//! 校验与自包含脚本 payload 定位。纯 Rust 实现，无 C/C++ 胶水。

mod package;
mod stub;
mod validate;
pub mod cursors;

pub use package::{package_theme, write_out_archive};
pub use stub::{build_stub, payload_offset, self_check, stub_kind, stream_archive_rooted, SYSTEM_ICONS_DIR};

/// 兼容别名：Python 版 `core.generate` 对应直接安装入口。
pub use python_install as generate;
pub use validate::validate_theme;

use std::path::Path;

use crate::errors;
use crate::archive_formats::Kind;
use crate::progress::{self, Progress};

pub const MARKER: &str = "XCUR_PAYLOAD_BELOW";
pub const BARRIER_PREFIX: &str = "XCUR_EXIT_BARRIER=";

/// 主题目录总字节数（进度用）。
pub fn scan_total_bytes(root: &Path) -> u64 {
    let mut total = 0u64;
    let mut stack = vec![root.to_path_buf()];
    while let Some(d) = stack.pop() {
        let rd = match std::fs::read_dir(&d) {
            Ok(r) => r,
            Err(_) => continue,
        };
        for e in rd.flatten() {
            let p = e.path();
            let ft = e.file_type().ok();
            if ft.as_ref().map(|t| t.is_symlink()).unwrap_or(false) {
                continue;
            }
            if ft.as_ref().map(|t| t.is_dir()).unwrap_or(false) {
                stack.push(p);
            } else if let Ok(m) = e.metadata() {
                total += m.len();
            }
        }
    }
    total
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Layout {
    Local,
    Bare,
}

impl Layout {
    pub fn parse(s: &str) -> Result<Self, String> {
        match s {
            "local" => Ok(Self::Local),
            "bare" => Ok(Self::Bare),
            _ => Err(format!("不支持的布局: {s}（应为 local|bare）")),
        }
    }
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Local => "local",
            Self::Bare => "bare",
        }
    }
}

/// 直接安装（目录或已打包归档均可）。返回安装目标目录。
pub fn python_install(
    src: &str,
    layout: Layout,
    install_path: Option<&str>,
    system_install: bool,
    sys_dir: &str,
    force_install: bool,
    argv_preview: &[String],
) -> String {
    use std::path::PathBuf;

    let mut prog = Progress::new(progress::tty_interactive());
    if !argv_preview.is_empty() {
        progress::eprint(&format!("{}argv: {}{}", *progress::C_DIM, argv_preview.join(" "), *progress::C_RESET));
    }

    let src_path = crate::meta::resolve_input_meta(src);
    let is_arc = src_path
        .file_name()
        .map(|n| crate::archive_formats::is_archive_name(Path::new(n)))
        .unwrap_or(false)
        || is_archive_magic(&src_path);

    let work: PathBuf;
    let theme_dir: PathBuf;
    if is_arc {
        work = std::env::temp_dir().join(format!("xcur_install_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&work);
        std::fs::create_dir_all(&work).unwrap_or_else(|e| errors::die(&format!("创建临时目录失败: {e}"), 1));
        errors::register_cleanup_dir(work.to_string_lossy().into_owned());
        stream_extract_auto(&src_path, &work);
        theme_dir = locate_theme_dir(&work);
    } else {
        work = src_path.clone();
        theme_dir = src_path.clone();
    }

    validate_theme(&theme_dir).unwrap_or_else(|e| errors::die(&e, 1));
    let name = theme_dir
        .file_name()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_else(|| "cursor-theme".to_string());

    let total = scan_total_bytes(&theme_dir);
    prog.set_total(total);

    let base = if system_install {
        PathBuf::from(sys_dir)
    } else if let Some(p) = install_path {
        PathBuf::from(p)
    } else {
        std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/tmp"))
            .join(".local/share/icons")
    };

    if !force_install && !system_install {
        check_platform_install();
    }

    let dest = match layout {
        Layout::Local => base.join(&name),
        Layout::Bare => base.clone(),
    };
    check_writable(&dest);

    copy_tree_report(&theme_dir, &dest, &mut prog);
    prog.finish();

    if crate::errors::interrupted() {
        errors::die("安装被取消", 130);
    }
    emit_installed(&name, &dest);
    dest.to_string_lossy().into_owned()
}

fn emit_installed(name: &str, dest: &std::path::Path) {
    progress::emit_json(&serde_json::json!({
        "event":"installed","name":name,"path":dest.to_string_lossy()
    }));
    progress::eprint(&format!("{}已安装 {} → {}{}", *progress::C_GREEN, name, dest.display(), *progress::C_RESET));
}

fn check_platform_install() {
    let os = std::env::consts::OS;
    if os == "linux" {
        return;
    }
    progress::eprint(&format!(
        "{}xcur-gen: 当前平台为 {os}，Xcursor 主题通常仅用于 Linux；如需继续请加 --force-install{}",
        *progress::C_YELLOW, *progress::C_RESET
    ));
    errors::die("非 Linux 平台：缺少 --force-install 或 --install-path", 13);
}

fn check_writable(d: &std::path::Path) {
    std::fs::create_dir_all(d).unwrap_or_else(|e| errors::die(&format!("无法创建目录 {}：{e}", d.display()), 13));
    let probe = d.join(".xcur_gen_write_probe");
    match std::fs::write(&probe, b"") {
        Ok(_) => {
            let _ = std::fs::remove_file(&probe);
        }
        Err(_) => errors::die(&format!("目录不可写: {}", d.display()), 13),
    }
}

fn copy_tree_report(src: &std::path::Path, dest: &std::path::Path, prog: &mut Progress) {
    let mut stack = vec![src.to_path_buf()];
    let mut rels: Vec<std::path::PathBuf> = Vec::new();
    while let Some(d) = stack.pop() {
        let rd = match std::fs::read_dir(&d) {
            Ok(r) => r,
            Err(_) => continue,
        };
        for e in rd.flatten() {
            let p = e.path();
            let ft = e.file_type().ok();
            if ft.as_ref().map(|t| t.is_dir()).unwrap_or(false) {
                stack.push(p.clone());
            }
            if ft.as_ref().map(|t| t.is_file()).unwrap_or(false) {
                if let Ok(rel) = p.strip_prefix(src) {
                    rels.push(rel.to_path_buf());
                }
            }
        }
    }
    rels.sort();
    for rel in rels {
        if crate::errors::interrupted() {
            return;
        }
        let s = src.join(&rel);
        let d = dest.join(&rel);
        if let Some(p) = d.parent() {
            let _ = std::fs::create_dir_all(p);
        }
        let sz = std::fs::metadata(&s).map(|m| m.len()).unwrap_or(0);
        prog.discovered(&rel.to_string_lossy(), sz);
        match std::fs::copy(&s, &d) {
            Ok(_) => {
                prog.completed(&rel.to_string_lossy(), sz);
            }
            Err(e) => errors::die(&format!("复制失败 {} → {}：{e}", s.display(), d.display()), 1),
        }
        // 保留可执行位（部分主题带 xcursor 辅助脚本）
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if let Ok(m) = std::fs::metadata(&s) {
                let mode = m.permissions().mode();
                let _ = std::fs::set_permissions(&d, std::fs::Permissions::from_mode(mode & 0o7777));
            }
        }
    }
    // 符号链接（光标别名常见）
    let mut stack2 = vec![src.to_path_buf()];
    while let Some(d) = stack2.pop() {
        let rd = match std::fs::read_dir(&d) {
            Ok(r) => r,
            Err(_) => continue,
        };
        for e in rd.flatten() {
            let p = e.path();
            let ft = e.file_type().ok();
            if ft.as_ref().map(|t| t.is_dir()).unwrap_or(false) {
                stack2.push(p.clone());
            }
            if ft.as_ref().map(|t| t.is_symlink()).unwrap_or(false) {
                let Ok(rel) = p.strip_prefix(src) else { continue };
                let dst = dest.join(rel);
                if let Some(parent) = dst.parent() {
                    let _ = std::fs::create_dir_all(parent);
                }
                #[cfg(unix)]
                if let Ok(target) = std::fs::read_link(&p) {
                    let _ = std::fs::remove_file(&dst);
                    let _ = std::os::unix::fs::symlink(&target, &dst);
                }
            }
        }
    }
}

pub fn is_archive_magic(p: &std::path::Path) -> bool {
    let Ok(mut f) = std::fs::File::open(p) else { return false };
    use std::io::Read;
    let mut b = [0u8; 8];
    let n = f.read(&mut b).unwrap_or(0);
    if n < 4 {
        return false;
    }
    if b[..4] == [0x50, 0x4b, 0x03, 0x04] {
        return true; // zip
    }
    if n >= 5 && b[..5] == *b"ustar" {
        return true;
    }
    if n >= 8 && b[..8] == *b"7z\xbc\xaf\x27\x1c" {
        return true;
    }
    if n >= 8 && b[..8] == *b"!<arch>\n" {
        return true;
    }
    if n >= 6 && (b[..6] == *b"070701" || b[..6] == *b"070702" || b[..6] == *b"070707") {
        return true;
    }
    false
}

fn stream_extract_auto(arc: &std::path::Path, dst: &std::path::Path) {
    use crate::archive_formats::Kind;
    // 按魔数分发（与 Python _is_archive 的魔数嗅探一致）
    let kind = detect_kind(arc);
    std::fs::create_dir_all(dst).ok();
    match kind {
        Kind::Zip => {
            let f = std::fs::File::open(arc).unwrap_or_else(|e| errors::die(&format!("打开归档失败: {e}"), 1));
            let mut z = zip::ZipArchive::new(f).unwrap_or_else(|e| errors::die(&format!("打开 zip 失败: {e}"), 1));
            if let Err(e) = z.extract(dst) {
                errors::die(&format!("解压 zip 失败: {e}"), 1);
            }
        }
        Kind::Tar | Kind::SevenZ | Kind::Ar | Kind::Cpio => {
            extract_tar_any(arc, dst);
        }
    }
}

fn detect_kind(p: &std::path::Path) -> Kind {
    use std::io::Read;
    let Ok(mut f) = std::fs::File::open(p) else { return Kind::Tar };
    let mut b = [0u8; 8];
    let n = f.read(&mut b).unwrap_or(0);
    if n >= 4 && b[..4] == [0x50, 0x4b, 0x03, 0x04] {
        return Kind::Zip;
    }
    if n >= 8 && b[..8] == *b"7z\xbc\xaf\x27\x1c" {
        return Kind::SevenZ;
    }
    if n >= 8 && b[..8] == *b"!<arch>\n" {
        return Kind::Ar;
    }
    if n >= 6 && (b[..6] == *b"070701" || b[..6] == *b"070702" || b[..6] == *b"070707") {
        return Kind::Cpio;
    }
    Kind::Tar
}

fn extract_tar_any(arc: &std::path::Path, dst: &std::path::Path) {
    let f = std::fs::File::open(arc).unwrap_or_else(|e| errors::die(&format!("打开归档失败: {e}"), 1));
    let mut arch = tar::Archive::new(f);
    if let Err(e) = arch.unpack(dst) {
        errors::die(&format!("解压失败（仅内置 tar/zip；ar/cpio/7z 需外部命令）：{e}"), 1);
    }
}

fn locate_theme_dir(root: &std::path::Path) -> std::path::PathBuf {
    if root.join("cursors").is_dir() {
        return root.to_path_buf();
    }
    let mut entries: Vec<_> = std::fs::read_dir(root)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.path().is_dir())
        .collect();
    entries.sort_by_key(|e| e.file_name());
    if entries.len() == 1 {
        let only = entries[0].path();
        if only.join("cursors").is_dir() {
            return only;
        }
    }
    for e in entries {
        let p = e.path();
        if p.join("cursors").is_dir() {
            return p;
        }
    }
    root.to_path_buf()
}
