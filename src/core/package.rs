//! 打包：package_theme（顶层目录唯一且等于主题名）与 --out-archive 抠取。


use crate::archive_formats::{self, Kind};
use crate::errors;
use crate::progress;

pub fn package_theme(name: &str, src: &str, out_opt: Option<&str>, pfmt: &str, level: Option<i32>) -> String {
    let base = crate::meta::resolve_input_meta(src);
    let theme = base.join(name);
    if !theme.is_dir() {
        errors::die(&format!("未在 {} 下找到主题目录 {}", base.display(), name), 1);
    }
    super::validate_theme(&theme).unwrap_or_else(|e| errors::die(&e, 1));
    let fmt = archive_formats::get(pfmt).unwrap_or_else(|| errors::die(&format!("不支持的归档格式: {pfmt}"), 2));
    let out = match out_opt {
        Some(o) => {
            let t = crate::meta::parse_output_meta(o);
            match t {
                crate::meta::OutputTarget::Path(p) => p.to_string_lossy().into_owned(),
                _ => errors::die("20142014package 76848f9351fa4ec563a553d78ddf5f84", 2),
            }
        }
        None => format!("{}.{}", name, fmt.ext),
    };
    let total = super::scan_total_bytes(&theme);
    let mut prog = progress::Progress::new(progress::tty_interactive());
    prog.set_total(total);
    let out_path = std::path::PathBuf::from(&out);
    let tmp = out_path.with_extension(format!("part{}", std::process::id()));
    {
        let f = std::fs::File::create(&tmp).unwrap_or_else(|e| errors::die(&format!("创建输出失败: {e}"), 1));
        match fmt.kind {
            Kind::Tar | Kind::Zip => {
                // 顶层目录 = 主题名：以父目录为根，只写 name/ 下条目
                let n = super::stream_archive_rooted(fmt, &base, name, f, level)
                    .unwrap_or_else(|e| errors::die(&format!("打包失败: {e}"), 1));
                prog.set_total(n);
                prog.completed(name, n);
            }
            _ => {
                let _ = f;
                errors::die(&format!("格式 {} 不支持打包写出", fmt.name), 2);
            }
        }
    }
    std::fs::rename(&tmp, &out_path).unwrap_or_else(|e| errors::die(&format!("重命名输出失败: {e}"), 1));
    prog.finish();
    progress::emit_json(&serde_json::json!({"event":"package","name":name,"out":out,"bytes":total}));
    progress::eprint(&format!("{}已打包 {} → {}{}", *progress::C_GREEN, name, out_path.display(), *progress::C_RESET));
    out
}



/// 从 install.sh 抠出内嵌归档（--out-archive）。
pub fn write_out_archive(installer: &str, out: Option<&str>) {
    let p = std::path::Path::new(installer);
    let bytes = std::fs::read(p).unwrap_or_else(|e| errors::die(&format!("读取安装器失败: {e}"), 1));
    let off = super::payload_offset(&bytes).unwrap_or_else(|| errors::die("未找到载荷屏障行，不是自包含安装器", 2));
    let payload = &bytes[off..];
    let outp = match out {
        Some(o) => std::path::PathBuf::from(o),
        None => p.with_extension("tar.gz"),
    };
    std::fs::write(&outp, payload).unwrap_or_else(|e| errors::die(&format!("写出归档失败: {e}"), 1));
    progress::eprint(&format!("{}已抠出归档: {}{}", *progress::C_GREEN, outp.display(), *progress::C_RESET));
}
