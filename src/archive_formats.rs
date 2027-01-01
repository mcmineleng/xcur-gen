//! 归档格式表。与 Python 版 `archive_formats.py` 对齐：
//! tar 家族（tar/tar.gz/tgz/tar.bz2/tbz2/tbz/tar.xz/txz/tar.zst/tzst）
//! + 外部命令家族（zip→unzip、7z→7z、ar→ar、cpio→cpio）。
//! Rust 实现里 tar 家族全部内置（flate2/bzip2/xz2/zstd），不依赖外部 tar。

use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TarComp {
    None,
    Gz,
    Bz2,
    Xz,
    Zst,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Tar,
    Zip,
    SevenZ,
    Ar,
    Cpio,
}

#[derive(Debug, Clone)]
pub struct Fmt {
    pub name: &'static str,
    pub kind: Kind,
    pub comp: TarComp,
    pub ext: &'static str,
    /// tar 命令行标志（生成脚本用）
    pub tar_flag: &'static str,
    /// 外部命令（非 tar 家族）
    pub cmd: Option<&'static str>,
    pub writable: bool,
}

const FMT_TAR: &[Fmt] = &[
    Fmt { name: "tar",     kind: Kind::Tar, comp: TarComp::None, ext: ".tar",     tar_flag: "",  cmd: None, writable: true },
    Fmt { name: "tar.gz",  kind: Kind::Tar, comp: TarComp::Gz,   ext: ".tar.gz",  tar_flag: "z", cmd: None, writable: true },
    Fmt { name: "tgz",     kind: Kind::Tar, comp: TarComp::Gz,   ext: ".tgz",     tar_flag: "z", cmd: None, writable: true },
    Fmt { name: "tar.bz2", kind: Kind::Tar, comp: TarComp::Bz2,  ext: ".tar.bz2", tar_flag: "j", cmd: None, writable: true },
    Fmt { name: "tbz2",    kind: Kind::Tar, comp: TarComp::Bz2,  ext: ".tbz2",    tar_flag: "j", cmd: None, writable: true },
    Fmt { name: "tbz",     kind: Kind::Tar, comp: TarComp::Bz2,  ext: ".tbz",     tar_flag: "j", cmd: None, writable: true },
    Fmt { name: "tar.xz",  kind: Kind::Tar, comp: TarComp::Xz,   ext: ".tar.xz",  tar_flag: "J", cmd: None, writable: true },
    Fmt { name: "txz",     kind: Kind::Tar, comp: TarComp::Xz,   ext: ".txz",     tar_flag: "J", cmd: None, writable: true },
    Fmt { name: "tar.zst", kind: Kind::Tar, comp: TarComp::Zst,  ext: ".tar.zst", tar_flag: "",  cmd: None, writable: true },
    Fmt { name: "tzst",    kind: Kind::Tar, comp: TarComp::Zst,  ext: ".tzst",    tar_flag: "",  cmd: None, writable: true },
];

const FMT_EXT: &[Fmt] = &[
    Fmt { name: "zip",  kind: Kind::Zip,    comp: TarComp::None, ext: ".zip",  tar_flag: "", cmd: Some("unzip"), writable: true },
    Fmt { name: "7z",   kind: Kind::SevenZ, comp: TarComp::None, ext: ".7z",   tar_flag: "", cmd: Some("7z"),    writable: true },
    Fmt { name: "ar",   kind: Kind::Ar,     comp: TarComp::None, ext: ".ar",   tar_flag: "", cmd: Some("ar"),    writable: true },
    Fmt { name: "cpio", kind: Kind::Cpio,   comp: TarComp::None, ext: ".cpio", tar_flag: "", cmd: Some("cpio"),  writable: true },
];

pub const STUB_FORMATS: &[&Fmt] = &{
    const A: &[&Fmt] = &[
        &FMT_TAR[0], &FMT_TAR[1], &FMT_TAR[2], &FMT_TAR[3], &FMT_TAR[4], &FMT_TAR[5],
        &FMT_TAR[6], &FMT_TAR[7], &FMT_TAR[8], &FMT_TAR[9],
        &FMT_EXT[0], &FMT_EXT[1], &FMT_EXT[2], &FMT_EXT[3],
    ];
    A
};
pub const STUB_DEFAULT: &str = "tar.gz";

/// 主题归档后缀嗅探顺序（长后缀在前）。
pub const ARCHIVE_SUFFIXES: &[&str] = &[
    ".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tgz", ".tbz2", ".tbz", ".txz", ".tzst",
    ".tar", ".zip", ".ar", ".cpio", ".7z",
];

const ALIASES: &[(&str, &str)] = &[
    ("gztar", "tar.gz"), ("targz", "tar.gz"), ("bztar", "tar.bz2"), ("tarbz2", "tar.bz2"),
    ("xztar", "tar.xz"), ("tarxz", "tar.xz"), ("zstd", "tar.zst"), ("tarzst", "tar.zst"),
    ("zst", "tar.zst"), ("tarball", "tar"),
];

pub fn get(name: &str) -> Option<&'static Fmt> {
    let n = name.to_lowercase();
    let n = ALIASES.iter().find(|(a, _)| *a == n).map(|(_, b)| *b).unwrap_or(n.as_str());
    STUB_FORMATS.iter().copied().find(|f| f.name == n)
}

pub fn tar_mode(f: &Fmt) -> &'static str {
    match f.comp {
        TarComp::None => "w",
        TarComp::Gz => "w:gz",
        TarComp::Bz2 => "w:bz2",
        TarComp::Xz => "w:xz",
        TarComp::Zst => "",
    }
}

pub fn is_tar(f: &Fmt) -> bool {
    f.kind == Kind::Tar
}

pub fn suffix_of(f: &Fmt) -> &'static str {
    f.ext
}

/// 压缩级别参数名（仅文档/提示用；Rust 端直接传给编码器）。
pub fn level_kwargs(comp: TarComp, _level: i32) -> &'static str {
    match comp {
        TarComp::Gz | TarComp::Bz2 => "compresslevel",
        TarComp::Xz => "preset",
        _ => "",
    }
}

pub fn tar_compressible(f: &Fmt) -> bool {
    f.comp != TarComp::None
}

/// 解析 CLI `--archive`。返回 Ok(fmt) 或 Err(错误消息)。
pub fn pick_format(s: &str) -> Result<&'static Fmt, String> {
    get(s).ok_or_else(|| format!("不支持的归档格式: {s}"))
}

/// 该格式是否能被 Rust 内置流式写出。
pub fn stream_accepts(f: &Fmt) -> bool {
    match f.kind {
        Kind::Tar => true,
        Kind::Zip => true,
        Kind::Ar => true,
        Kind::Cpio => false,
        Kind::SevenZ => have_7z_writer(),
    }
}

pub fn have_7z_writer() -> bool {
    which("7z").is_some() || which("7za").is_some() || cfg!(feature = "sevenz")
}

pub fn cli_ok(f: &Fmt) -> bool {
    match f.kind {
        Kind::Tar => true,
        _ => f.cmd.and_then(which).is_some() || (f.kind == Kind::SevenZ && have_7z_writer()),
    }
}

fn which(cmd: &str) -> Option<std::path::PathBuf> {
    let path = std::env::var_os("PATH")?;
    for d in std::env::split_paths(&path) {
        let p = d.join(cmd);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

pub fn is_archive_name(p: &Path) -> bool {
    let s = p.to_string_lossy().to_lowercase();
    ARCHIVE_SUFFIXES.iter().any(|e| s.ends_with(e))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn aliases() {
        assert_eq!(get("gztar").unwrap().name, "tar.gz");
        assert_eq!(get("TXZ").unwrap().name, "tar.xz");
        assert!(pick_format("nope").is_err());
    }
}
