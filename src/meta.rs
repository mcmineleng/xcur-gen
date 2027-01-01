//! `@` 元名层：输入 `@stdin` / `@fd:N` / `@N` / `@http(s)://…`；
//! 输出 `@stdout` / `@stderr` / `@fd:N`。与 Python 版 `meta.py` 行为对齐。

use std::os::fd::IntoRawFd;
use std::fs::File;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

use crate::errors;
use crate::progress;

pub const CLEANUP_DIRS: &[&str] = &[];

pub fn is_meta_name(s: &str) -> bool {
    s.starts_with('@')
}

fn materialize_fd(fd: i32) -> PathBuf {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 65536];
    loop {
        match unsafe_read(fd, &mut chunk) {
            Ok(0) => break,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
            Err(_) => break,
        }
    }
    let mut p = std::env::temp_dir();
    p.push(format!("xcur_fd_{}_{}", std::process::id(), fd));
    let mut f = File::create(&p).unwrap_or_else(|e| errors::die(&format!("无法创建临时文件: {e}"), 1));
    f.write_all(&buf).unwrap_or_else(|e| errors::die(&format!("写入临时文件失败: {e}"), 1));
    errors::register_cleanup_dir(p.to_string_lossy().into_owned());
    p
}

#[cfg(unix)]
fn unsafe_read(fd: i32, buf: &mut [u8]) -> Result<usize, std::io::Error> {
    use std::os::unix::io::FromRawFd;
    let mut f = unsafe { File::from_raw_fd(fd) };
    let r = f.read(buf);
    let _ = f.into_raw_fd();
    r
}
#[cfg(not(unix))]
fn unsafe_read(_fd: i32, _buf: &mut [u8]) -> Result<usize, std::io::Error> {
    Err(std::io::Error::other("fd 读取仅支持 Unix"))
}

fn download_url(url: &str) -> PathBuf {
    progress::emit_json(&serde_json::json!({"event":"download_start","url":url}));
    let resp = ureq::get(url)
        .set("User-Agent", "xcur-gen")
        .timeout(std::time::Duration::from_secs(120))
        .call()
        .unwrap_or_else(|e| errors::die(&format!("下载失败 {url}: {e}"), 1));
    let path = resp.get_url().path().to_string();
    let fname = Path::new(&path)
        .file_name()
        .map(|s| s.to_string_lossy().into_owned())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "xcur_url.bin".to_string());
    let fname = if fname.ends_with(".tar.gz") || fname.ends_with(".tar.xz") || fname.ends_with(".tar.bz2") {
        fname
    } else {
        format!("{}.bin", fname)
    };
    let mut tmp = std::env::temp_dir();
    tmp.push(format!("xcur_url_{}_{}", std::process::id(), fname));
    let mut body = Vec::new();
    let mut reader = resp.into_reader();
    let _ = reader.read_to_end(&mut body);
    std::fs::write(&tmp, &body).unwrap_or_else(|e| errors::die(&format!("写入下载文件失败: {e}"), 1));
    errors::register_cleanup_dir(tmp.to_string_lossy().into_owned());
    progress::emit_json(&serde_json::json!({"event":"download_done","size":body.len() as u64}));
    tmp
}

/// 解析输入元名。返回本地路径；`@http` 等会下载到临时文件。
pub fn resolve_input_meta(name: &str) -> PathBuf {
    if let Some(rest) = name.strip_prefix('@') {
        if rest == "stdin" {
            return materialize_fd(0);
        }
        if let Some(fd) = rest.strip_prefix("fd:") {
            let n: i32 = fd.parse().unwrap_or_else(|_| errors::die(&format!("非法 fd: {fd}"), 2));
            return materialize_fd(n);
        }
        if rest.chars().all(|c| c.is_ascii_digit()) {
            let n: i32 = rest.parse().unwrap_or_else(|_| errors::die(&format!("非法 fd: {rest}"), 2));
            return materialize_fd(n);
        }
        if rest.starts_with("http://") || rest.starts_with("https://") {
            return download_url(name);
        }
        errors::die(&format!("无法识别的 @ 输入名: {name}（支持 @stdin / @fd:N / @N / @http(s)://…）"), 2);
    }
    PathBuf::from(name)
}

pub enum OutputTarget {
    Path(PathBuf),
    Fd(i32),
    None,
}

/// 解析输出元名。`-o` 仅接受路径或 `@fd:N`（CLI 层限定）。
pub fn parse_output_meta(s: &str) -> OutputTarget {
    if let Some(rest) = s.strip_prefix('@') {
        if rest == "stdout" || rest == "fd:1" {
            return OutputTarget::Fd(1);
        }
        if rest == "stderr" || rest == "fd:2" {
            return OutputTarget::Fd(2);
        }
        if let Some(fd) = rest.strip_prefix("fd:") {
            let n: i32 = fd.parse().unwrap_or_else(|_| errors::die(&format!("非法 fd: {fd}"), 2));
            if n < 0 {
                errors::die("fd 不能为负数", 2);
            }
            return OutputTarget::Fd(n);
        }
        errors::die(&format!("无法识别的 @ 输出名: {s}"), 2);
    }
    if s.is_empty() {
        OutputTarget::None
    } else {
        OutputTarget::Path(PathBuf::from(s))
    }
}

/// 打开输出目标。返回 (writer, 是否需落盘后 rename, 展示名)。
pub struct OpenOutput {
    pub path: Option<PathBuf>,
    pub fd: Option<i32>,
    pub display: String,
}

pub fn open_output_fd(kind: &str, value: Option<&str>, path_fallback: Option<&Path>) -> OpenOutput {
    if let Some(v) = value {
        match parse_output_meta(v) {
            OutputTarget::Fd(fd) => OpenOutput { path: None, fd: Some(fd), display: format!("@fd:{fd}") },
            OutputTarget::Path(p) => OpenOutput { path: Some(p.clone()), fd: None, display: p.to_string_lossy().into_owned() },
            OutputTarget::None => OpenOutput { path: None, fd: None, display: format!("@{kind}") },
        }
    } else {
        let p = path_fallback.map(|p| p.to_path_buf()).unwrap_or_else(|| PathBuf::from(format!("{kind}.out")));
        OpenOutput { path: Some(p.clone()), fd: None, display: p.to_string_lossy().into_owned() }
    }
}
