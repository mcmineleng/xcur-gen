//! 主题目录校验：cursors/ 非空、index.theme 含 [Icon Theme]。

use std::path::Path;

pub fn validate_theme(dir: &Path) -> Result<(), String> {
    if !dir.is_dir() {
        return Err(format!("不是目录: {}", dir.display()));
    }
    let cur = dir.join("cursors");
    if !cur.is_dir() {
        return Err(format!("主题缺少 cursors/ 目录: {}", dir.display()));
    }
    let nonempty = std::fs::read_dir(&cur)
        .map(|mut r| r.next().is_some())
        .unwrap_or(false);
    if !nonempty {
        return Err(format!("cursors/ 为空: {}", cur.display()));
    }
    for f in ["index.theme", "cursor.theme"] {
        let p = dir.join(f);
        if p.is_file() {
            let s = std::fs::read_to_string(&p).unwrap_or_default();
            if !s.lines().any(|l| l.trim() == "[Icon Theme]") {
                return Err(format!("{} 缺少 [Icon Theme] 段", p.display()));
            }
        }
    }
    Ok(())
}
