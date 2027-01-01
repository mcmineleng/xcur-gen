//! 平台样式策略（对齐 Python theme.py）：
//! * 原生平台（Linux 等，非 Windows/macOS）：跟随系统，绝不注入全局样式表
//! * Windows/macOS：浅色 Fusion + Breeze 风格 token
//! egui 下「跟随系统」由 egui 原生风格实现；这里只提供 token 与判定。

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Token { Window, Base, Surface, Border, Text, TextDim, TextFaint, Accent, AccentHover, AccentText, Ok, Warn, Error, ProgressChunk, MonoBg, MonoFg }

pub const BREEZE_LIGHT: [(&str, &str); 17] = [
    ("window", "#eff0f1"), ("base", "#ffffff"), ("surface", "#f5f6f7"), ("border", "#c8cace"),
    ("text", "#232629"), ("text_dim", "#7a7d81"), ("text_faint", "#a0a3a7"), ("accent", "#3daee9"),
    ("accent_hover", "#2f9bd4"), ("accent_text", "#ffffff"), ("ok", "#27ae60"), ("warn", "#f39c1f"),
    ("error", "#e74c3c"), ("progress_chunk", "#3daee9"), ("mono_bg", "#ffffff"), ("mono_fg", "#31363b"),
    ("", ""),
];

pub fn is_native_platform() -> bool {
    !(cfg!(target_os = "windows") || cfg!(target_os = "macos"))
}

pub fn hex(t: Token) -> &'static str {
    let k = match t {
        Token::Window => "window", Token::Base => "base", Token::Surface => "surface", Token::Border => "border",
        Token::Text => "text", Token::TextDim => "text_dim", Token::TextFaint => "text_faint",
        Token::Accent => "accent", Token::AccentHover => "accent_hover", Token::AccentText => "accent_text",
        Token::Ok => "ok", Token::Warn => "warn", Token::Error => "error",
        Token::ProgressChunk => "progress_chunk", Token::MonoBg => "mono_bg", Token::MonoFg => "mono_fg",
    };
    BREEZE_LIGHT.iter().find(|(n, _)| *n == k).map(|(_, v)| *v).unwrap_or("#000000")
}

pub fn rgba(t: Token) -> [u8; 4] {
    let h = hex(t);
    let b = h.trim_start_matches('#');
    let parse = |s: &str| u8::from_str_radix(s, 16).unwrap_or(0);
    [parse(&b[0..2]), parse(&b[2..4]), parse(&b[4..6]), 255]
}

/// 原生平台：no-op（绝不覆盖系统主题）；其他平台：返回浅色 token 供 egui 视觉使用。
pub fn apply_app_style() -> Option<&'static [(&'static str, &'static str)]> {
    if is_native_platform() { None } else { Some(&BREEZE_LIGHT[..16]) }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tokens() { assert_eq!(hex(Token::Accent), "#3daee9"); assert_eq!(rgba(Token::Accent), [0x3d, 0xae, 0xe9, 255]); }
}
