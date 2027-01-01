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


def ensure_native_style(app: QApplication) -> None:
    """Linux/原生平台：尽最大努力让 Qt 用上"系统样式"（Breeze 等）。

    背景：PySide6 官方 wheel 自带的 Qt 只编译了 Fusion/Windows 两个样式插件，
    没有 Breeze；系统包（pacman -S pyside6）链接系统 Qt，插件目录里有 breeze6.so，
    才能跟随 KDE。这里做两件低风险的事：
      1) 把常见系统 Qt 插件路径 addLibraryPath 补进去；
      2) 能创建到 Breeze 就主动 setStyle，拿不到就保持系统默认、绝不强设 Fusion。
    全程 try 包裹，任何一步失败都静默退回，不影响启动。
    """
    from PySide6.QtCore import QCoreApplication
    for p in (
        "/usr/lib/qt6/plugins", "/usr/lib64/qt6/plugins",
        "/usr/local/lib/qt6/plugins", "/usr/local/lib64/qt6/plugins",
    ):
        try:
            QCoreApplication.addLibraryPath(p)
        except Exception:
            pass
    try:
        names = QStyleFactory.keys()
        for cand in ("Breeze", "breeze"):
            if cand in names:
                st = QStyleFactory.create(cand)
                if st is not None:
                    app.setStyle(st)
                    break
    except Exception:
        pass


def apply_app_style(app: QApplication) -> None:
    """在 QApplication 建好后调用一次。

    Linux / 其他：跟随系统 Qt 主题（尽力启用 Breeze），不铺任何全局 QSS。
    Windows / macOS：Fusion + Breeze 浅色兜底。
    """
    if is_native_platform():
        # 跟随系统：不 setPalette、不铺全局 QSS；仅尽力确保系统样式(Breeze)生效。
        ensure_native_style(app)
        return
    _apply_fusion_light(app)


def qss_tokens() -> dict:
    """供控件内联样式取色的 token 字典（浅色）。"""
    return dict(TOKENS)


def _expand_tokens(qss):
    """把 QSS 里的 ``{t_text}`` 之类占位替换成当前 TOKENS 真实值。"""
    if not qss:
        return qss
    try:
        return qss.format(**{f"t_{k}": v for k, v in TOKENS.items()})
    except Exception:
        return qss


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
    qss = _expand_tokens(qss)
    if widget is not None:
        try:
            widget.setStyleSheet(qss)
        except Exception:
            pass
        return None
    return qss


def set_style(widget, qss):
    """给单个控件铺 QSS，仅兜底平台生效；原生平台是 no-op（保持原生绘制）。

    注意：**原生平台绝对不调用 widget.setStyleSheet**，哪怕传空串也不行——
    只要碰过 setStyleSheet，Qt 就把该控件切到 StyleSheet 绘制路径，
    Breeze/原生引擎的绘制被绕开，外观就“掉样式 / 像手搓”。
    """
    style(qss, widget)


def maybe_style(widget, qss):
    """``w.setStyleSheet(theme.style(x) or "")`` 的安全替代。

    旧写法在原生平台会把 ``None`` 变成 ``""`` 从而 **清空控件已有 QSS**，
    导致样式丢失。这里原生平台直接返回、完全不碰 setStyleSheet；
    兜底平台才真正施加。返回 widget 方便链式。
    """
    if is_native_platform():
        return widget
    if not qss:
        return widget
    try:
        widget.setStyleSheet(qss)
    except Exception:
        pass
    return widget


def color_text(text=None):
    """返回一段“仅设文字颜色”的 QSS：原生平台返回 None（不铺），兜底返回浅色文字。"""
    if is_native_platform():
        return None
    return f"color:{TOKENS['text']};"


def color_dim(text=None):
    """次要文字色；原生平台 None。"""
    if is_native_platform():
        return None
    return f"color:{TOKENS['text_dim']};"


def native_file_dialog(kind, parent, title, start_dir, filt=""):
    """弹出**系统原生**文件/目录选择对话框，返回选中路径（取消返回空串）。

    kind: "dir" | "open" | "save"。

    为什么不用 ``QFileDialog.getExistingDirectory`` 等静态方法：
      * Qt 静态方法在 Linux 上不保证走原生，常退化成 Qt 自绘（看着像“手搓”弹窗）；
      * **只要 app/控件存在 QSS，Qt 就会强制用自绘对话框**（样式表与原生对话框
        互斥）。兜底平台（Win/Mac）铺了 app 级 QSS，所以这里弹框前临时摘掉
        app 级 QSS，弹完再装回，确保原生对话框能真正起来。
    """
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtCore import Qt

    app = QApplication.instance()
    # 确保“允许原生对话框”属性打开（自绘只能由 DontUseNativeDialog 显式触发）
    try:
        app.setAttribute(Qt.AA_DontUseNativeDialogs, False)
    except Exception:
        pass

    # 兜底平台铺了 app 级 QSS 会让 Qt 强制自绘对话框 -> 弹框前临时摘掉
    saved_ss = None
    if app is not None:
        try:
            saved_ss = app.styleSheet()
            if saved_ss:
                app.setStyleSheet("")
        except Exception:
            saved_ss = None

    try:
        # 用静态方法：Qt 官方路径，Linux 上才会真正走桌面原生后端
        # （KDE=Breeze / GNOME=Portal-Gtk）。自己 new QFileDialog + setFileMode
        # + exec() 在 Linux 容易退化成 Qt 自绘（看着像“手搓弹窗”）。
        if kind == "dir":
            d = QFileDialog.getExistingDirectory(parent, title, start_dir)
            return d or ""
        if kind == "save":
            sel = filt or "所有文件 (*)"
            path, _ = QFileDialog.getSaveFileName(parent, title, start_dir, sel)
            return path or ""
        # open
        sel = filt or "所有文件 (*)"
        path, _ = QFileDialog.getOpenFileName(parent, title, start_dir, sel)
        return path or ""
    finally:
        if app is not None and saved_ss:
            try:
                app.setStyleSheet(saved_ss)
            except Exception:
                pass
