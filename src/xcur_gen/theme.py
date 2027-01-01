"""GUI 平台样式策略。

设计原则（见用户要求）：
  * Linux / 其他 Unix：完全不干预样式，跟随系统 Qt 平台主题
    （KDE 上通常是 Breeze、GNOME 上 Adwaita/gtk，兜底 Qt 自带 Fusion）。
    不调用 setStyle、不铺全局 QSS，避免破坏原生外观。
  * Windows / macOS：这些平台没有统一的“跟随系统深浅”的 Widget 样式
    （Win 的 windowsvista 不跟深色、mac 样式较旧），统一用 Qt 自带 Fusion
    作为跨平台一致兜底，并配一套“Breeze 浅色”风格的调色板 + 轻量 QSS。

对外只暴露：
  * apply_app_style(app) -> None   在 QApplication 建好后调用一次
  * is_native_platform() -> bool   True=跟随系统（Linux/其他）; False=用兜底浅色
  * TOKENS                         当前生效的配色 token（供控件内联样式引用）
"""

from __future__ import annotations

import platform

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

_SYSTEM = platform.system()

# ---- Breeze 浅色调色板（Windows / macOS 兜底用，贴近 KDE Breeze 浅色）----
# 只定义语义 token；控件内联样式统一从这里取，避免散落硬编码深色。
_BREEZE_LIGHT = {
    "window":     "#eff0f1",   # 窗口/主背景
    "base":       "#ffffff",   # 输入框/文本区底色
    "surface":    "#f5f6f7",   # 侧栏/卡片
    "border":     "#c8cace",
    "text":       "#232629",   # 主文字
    "text_dim":   "#7a7d81",   # 次要文字
    "text_faint": "#a0a3a7",   # 更弱的说明文字
    "accent":     "#3daee9",   # Breeze 蓝（高亮/进度/焦点）
    "accent_hover": "#2f9bd4",
    "accent_text": "#ffffff",
    "ok":         "#27ae60",
    "warn":       "#f39c1f",
    "error":      "#e74c3c",
    "progress_chunk": "#3daee9",
    "mono_bg":    "#ffffff",
    "mono_fg":    "#31363b",
}

# 深色（仅留作将来“强制深色”开关；当前默认不用）
_CATPPUCCIN_DARK = {
    "window": "#1e1e2e", "base": "#11111b", "surface": "#181825",
    "border": "#45475a", "text": "#cdd6f4", "text_dim": "#a6adc8",
    "text_faint": "#6c7086", "accent": "#cba6f7", "accent_hover": "#b4befe",
    "accent_text": "#1e1e2e", "ok": "#a6e3a1", "warn": "#f9e2af",
    "error": "#f38ba8", "progress_chunk": "#cba6f7",
    "mono_bg": "#11111b", "mono_fg": "#a6adc8",
}


def is_native_platform() -> bool:
    """Linux / 其他 Unix -> True（跟随系统）；Windows / macOS -> False（用兜底）。"""
    return _SYSTEM not in ("Windows", "Darwin")


def _pick_tokens():
    # 当前策略：原生平台也给出一套 token（浅色），但 apply_app_style 不会强制铺样式。
    # 控件内联样式在原生平台上应尽量少用；真要用时取浅色，避免在 Linux 深色主题下反差过大。
    return dict(_BREEZE_LIGHT)


TOKENS = _pick_tokens()


def _apply_fusion_light(app: QApplication) -> None:
    """Windows / macOS：Fusion + Breeze 浅色调色板 + 极简 QSS。"""
    # 1) 优先 Fusion（跨平台一致、支持深色/浅色切换）；拿不到就保留系统默认
    try:
        style = QStyleFactory.create("Fusion")
        if style is not None:
            app.setStyle(style)
    except Exception:
        pass

    # 2) 调色板：用 Breeze 浅色铺一遍，保证按钮/输入/高亮一致
    t = TOKENS
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(t["window"]))
    pal.setColor(QPalette.WindowText, QColor(t["text"]))
    pal.setColor(QPalette.Base, QColor(t["base"]))
    pal.setColor(QPalette.AlternateBase, QColor(t["surface"]))
    pal.setColor(QPalette.Text, QColor(t["text"]))
    pal.setColor(QPalette.Button, QColor(t["window"]))
    pal.setColor(QPalette.ButtonText, QColor(t["text"]))
    pal.setColor(QPalette.Highlight, QColor(t["accent"]))
    pal.setColor(QPalette.HighlightedText, QColor(t["accent_text"]))
    pal.setColor(QPalette.ToolTipBase, QColor(t["base"]))
    pal.setColor(QPalette.ToolTipText, QColor(t["text"]))
    pal.setColor(QPalette.PlaceholderText, QColor(t["text_dim"]))
    app.setPalette(pal)

    # 3) 极简 QSS：只补调色板管不到的圆角/间距，不重绘所有控件（保留原生质感）
    app.setStyleSheet(f"""
        QWidget {{ font-family:"Microsoft YaHei","PingFang SC","WenQuanYi Micro Hei",sans-serif; }}
        QTextEdit, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox {{
            background:{t['base']}; color:{t['text']};
            border:1px solid {t['border']}; border-radius:5px; padding:3px 6px;
        }}
        QProgressBar {{ background:{t['base']}; border:1px solid {t['border']};
            border-radius:5px; text-align:center; color:{t['text']}; }}
        QProgressBar::chunk {{ background:{t['progress_chunk']}; border-radius:4px; }}
        QPushButton {{ padding:5px 14px; border:1px solid {t['border']};
            border-radius:5px; background:{t['window']}; }}
        QPushButton:hover {{ border-color:{t['accent']}; }}
        QGroupBox {{ border:1px solid {t['border']}; border-radius:6px;
            margin-top:8px; padding-top:8px; }}
    """)


def apply_app_style(app: QApplication) -> None:
    """在 QApplication 建好后调用一次。

    Linux / 其他：什么都不做（跟随系统 Qt 主题，含 Breeze/Adwaita/Fusion 兜底）。
    Windows / macOS：Fusion + Breeze 浅色兜底。
    """
    if is_native_platform():
        # 跟随系统：不 setStyle、不 setPalette、不铺全局 QSS。
        return
    _apply_fusion_light(app)


def qss_tokens() -> dict:
    """供控件内联样式取色的 token 字典（浅色）。"""
    return dict(TOKENS)


def style(qss, widget=None):
    """统一的 setStyleSheet 守卫——控件样式一律走这里，别再直接调 setStyleSheet。

    原生平台（Linux/Breeze 等）：**永远不铺 QSS**，直接返回 None。
      只要控件被 setStyleSheet 过，Qt 就切到 StyleSheet 绘制路径，
      原生引擎（Breeze）的绘制被整个绕开，界面就“不像系统、像手搓”。
      所以原生平台必须一行 QSS 都不施加，让 Breeze 全权绘制。
    兜底平台（Win/Mac）：把 qss 真正施加到 widget（或返回给调用方自行 set）。

    用法：
        theme.style(w, "QPushButton{...}")   # 传 widget：帮你在非原生平台 set
        或
        w.setStyleSheet(theme.style("...") or "")
    """
    if is_native_platform():
        return None
    if widget is not None:
        try:
            widget.setStyleSheet(qss)
        except Exception:
            pass
        return None
    return qss


def set_style(widget, qss):
    """给单个控件铺 QSS，仅兜底平台生效；原生平台是 no-op（保持原生绘制）。"""
    style(qss, widget)
