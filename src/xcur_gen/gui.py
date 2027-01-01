"""xcur-gen 图形界面（Fluent Design 版）。

基于 QFluentWidgets（PySide6-Fluent-Widgets），提供 Win11 Fluent 风格外观，
不依赖系统 Qt 主题、不铺任何手写 QSS。GUI 直接调用包内函数（generate /
python_install / package_theme），不启动子进程。

依赖：pip install "xcur-gen[gui]"（会带 PySide6-Fluent-Widgets）。
若运行环境没装 qfluentwidgets，run_gui() 直接把安装提示打到 stderr 并返回
非零退出码（不弹 GUI 框——缺依赖是环境问题，不该伪装成 GUI 正常运行）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import (
    QObject, QThread, Signal, Qt, QPropertyAnimation, QEasingCurve, QTimer,
)
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
    QStackedWidget, QVBoxLayout, QWidget, QFrame, QGraphicsOpacityEffect,
)
from PySide6.QtCore import QPropertyAnimation, QEasingCurve, QTimer
from .anim import AnimatedProgressBar, EASE, EASE_OUT, EASE_BACK

# ---- Fluent 组件（缺失时惰性报错，避免无 GUI 环境 import 崩）----
try:
    from qfluentwidgets import (
        FluentIcon as FIF,
        FluentWindow,
        NavigationItemPosition,
        PrimaryPushButton,
        PushButton,
        ComboBox,
        SpinBox,
        CheckBox,
        RadioButton,
        LineEdit,
        BodyLabel,
        CaptionLabel,
        ProgressBar,
        SubtitleLabel,
        TextEdit,
        InfoBar,
        InfoBarPosition,
    )
    _FLUENT_OK = True
    _FLUENT_ERR = ""
except Exception as _e:  # pragma: no cover - 仅无 GUI 依赖环境
    _FLUENT_OK = False
    _FLUENT_ERR = str(_e)


# ======================= 工作线程 =======================
class Worker(QObject):
    done = Signal(int)          # 返回码，0=成功，130=中断，其他=失败
    log = Signal(str)
    progress = Signal(int, str)  # 百分比, 当前文件
    progress_size = Signal(int, int)  # 已完成字节, 总字节

    def __init__(self, func, kwargs):
        super().__init__()
        self._func = func
        self._kwargs = kwargs
        self._cancel = False

    def cancel(self):
        self._cancel = True
        try:
            from . import errors as _er
            _er.INTERRUPTED = True
        except Exception:
            pass

    def run(self):
        # 把进度/日志接到 GUI 信号
        try:
            from . import progress as _p
            orig_eprint = _p.eprint

            def _gui_eprint(*args, **_k):
                self.log.emit(" ".join(str(a) for a in args))
            _p.eprint = _gui_eprint
        except Exception:
            orig_eprint = None
        # 关键：core 里 package_theme/install 等会自己 new Progress()，
        # 进度只走 emit_json(终端)。这里 monkey-patch Progress，把
        # completed/finish 桥到 worker.progress 信号，GUI 才有进度。
        # 节流：跨线程信号按 ~60Hz 合并，避免每文件都塞爆主线程事件循环。
        try:
            import time as _t
            from . import progress as _pmod
            _OrigProgress = _pmod.Progress
            _throttle_hz = 60.0
            _min_interval = 1.0 / _throttle_hz

            class _GuiProgress(_OrigProgress):
                def __init__(self, *a, **k):
                    super().__init__(*a, **k)
                    self._last_emit = 0.0
                    self._done_size = 0
                    self._total_size = 0
                    self._pending_pct = 0
                    self._pending_name = ""

                def _emit_throttled(self, force=False):
                    now = _t.monotonic()
                    if force or (now - self._last_emit) >= _min_interval:
                        self._last_emit = now
                        _sig.emit(int(self._pending_pct), str(self._pending_name))
                        _sigsize.emit(int(self._done_size), int(self._total_size))

                def set_total(self, total):
                    super().set_total(total)
                    self._total_size = int(getattr(self, "total_bytes", 0) or 0)
                    self._pending_pct = 0
                    self._last_emit = 0.0
                    _sig.emit(0, "")
                    _sigsize.emit(0, int(self._total_size))

                def completed(self, n, size):
                    try:
                        sb = int(getattr(size, "value", size) or 0)
                    except Exception:
                        sb = 0
                    super().completed(n, size)
                    try:
                        self._done_size = int(getattr(self, "done_bytes", 0) or 0)
                        self._total_size = int(getattr(self, "total_bytes", 0) or 0)
                    except Exception:
                        self._done_size += sb
                    self._pending_pct = int(round(self._pct()))
                    self._pending_name = n
                    self._emit_throttled()

                def finish(self):
                    super().finish()
                    # 收尾强制补发 100%，保证定格
                    self._pending_pct = 100
                    self._emit_throttled(force=True)

            # 用一条直连信号做线程安全投递（worker 线程 → 主线程）
            _sig = self.progress
            _sigsize = self.progress_size
            _pmod.Progress = _GuiProgress
            try:
                _pmod.emit_json = lambda *a, **k: None  # 终端JSON不进GUI
            except Exception:
                pass
        except Exception:
            pass
        try:
            rc = self._func(**self._kwargs)
            self.done.emit(int(rc or 0))
        except Exception as e:
            self.log.emit(f"错误：{e}")
            self.done.emit(1)
        finally:
            try:
                from . import errors as _er
                _er.INTERRUPTED = False
            except Exception:
                pass


# ======================= 通用路径选择行 =======================
class _PathRow(QWidget):
    """标签 + 输入框 + 浏览按钮。用原生文件对话框。"""

    def __init__(self, label, placeholder="", is_dir=True, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        from qfluentwidgets import LineEdit
        self.edit = LineEdit(self)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        h.addWidget(BodyLabel(label), 0)
        h.addWidget(self.edit, 1)
        self._is_dir = is_dir
        self.btn = PushButton("浏览", self)
        self.btn.clicked.connect(self._pick)
        h.addWidget(self.btn, 0)

    def _pick(self):
        start = self.edit.text().strip() or str(Path.home())
        if self._is_dir:
            d = QFileDialog.getExistingDirectory(self, "选择目录", start)
            if d:
                self.edit.setText(d)
        else:
            f, _ = QFileDialog.getOpenFileName(self, "选择文件", start)
            if f:
                self.edit.setText(f)

    def text(self):
        return self.edit.text().strip()


# ======================= 页面基类 =======================
class BasePage(QWidget):
    def __init__(self, title, desc, parent=None):
        super().__init__(parent)
        self.setObjectName(title)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(10)
        h = SubtitleLabel(title, self)
        lay.addWidget(h)
        d = CaptionLabel(desc, self)
        d.setWordWrap(True)
        lay.addWidget(d)
        lay.addSpacing(6)

    # 子类实现：返回传给 core 函数的参数 dict
    def collect(self):
        return {}

    # 子类实现：返回 (func, kwargs)
    def run_spec(self):
        raise NotImplementedError


# ======================= 打包页 =======================
class PackagePage(BasePage):
    def __init__(self, parent=None):
        super().__init__("打包", "把光标主题目录打成桌面可识别的图标主题归档。", parent)
        self.src = _PathRow("主题目录", "含 cursors/ 与 index.theme 的目录", is_dir=True)
        self.out = _PathRow("输出文件", "留空=输出目录/<主题名>.tar.gz", is_dir=False)
        self.pdir = _PathRow("输出目录", "默认当前目录", is_dir=True)
        self.pdir.edit.setText(".")
        self.layout().addWidget(self.src)
        self.layout().addWidget(self.out)
        self.layout().addWidget(self.pdir)
        self.layout().addSpacing(8)
        # 选项行
        opt = QHBoxLayout()
        opt.setSpacing(10)
        self.fmt = ComboBox(self)
        self.fmt.addItems(["tar.gz", "tar", "tar.xz", "tar.bz2", "zip"])
        self.level = SpinBox(self)
        self.level.setRange(-1, 9)
        self.level.setValue(-1)
        self.level.setToolTip("压缩级别 0-9，-1=默认")
        self.comp = CheckBox("压缩", self)
        self.comp.setChecked(True)
        opt.addWidget(BodyLabel("格式"))
        opt.addWidget(self.fmt)
        opt.addSpacing(10)
        opt.addWidget(BodyLabel("级别"))
        opt.addWidget(self.level)
        opt.addSpacing(10)
        opt.addWidget(self.comp)
        opt.addStretch(1)
        self.layout().addLayout(opt)
        self.layout().addStretch(1)

    def collect(self):
        return {
            "src": self.src.text(),
            "package_dir": self.pdir.text() or ".",
            "out_opt": self.out.text() or None,
            "pfmt": self.fmt.currentText(),
            "level": None if self.level.value() == -1 else self.level.value(),
            "comp": self.comp.isChecked(),
        }

    def run_spec(self):
        from . import package_theme
        c = self.collect()
        return package_theme, dict(
            src=c["src"], package_dir=c["package_dir"], comp=c["comp"],
            out_opt=c["out_opt"], pfmt=c["pfmt"], level=c["level"],
        )


# ======================= 生成脚本页 =======================
class GeneratePage(BasePage):
    def __init__(self, parent=None):
        super().__init__("生成脚本", "生成自包含 bash 安装器（内嵌 payload）。", parent)
        self.src = _PathRow("主题目录", "含 cursors/ 与 index.theme 的目录", is_dir=True)
        self.out = _PathRow("输出脚本", "如 install.sh", is_dir=False)
        self.layout().addWidget(self.src)
        self.layout().addWidget(self.out)
        self.layout().addSpacing(8)
        opt = QHBoxLayout()
        opt.setSpacing(10)
        self.layout_sel = ComboBox(self)
        self.layout_sel.addItems(["local", "bare"])
        self.pfmt = ComboBox(self)
        self.pfmt.addItems(["tar.gz", "tar", "tar.xz", "tar.bz2", "zip"])
        self.comp = CheckBox("压缩", self)
        self.comp.setChecked(True)
        opt.addWidget(BodyLabel("布局"))
        opt.addWidget(self.layout_sel)
        opt.addSpacing(10)
        opt.addWidget(BodyLabel("归档"))
        opt.addWidget(self.pfmt)
        opt.addSpacing(10)
        opt.addWidget(self.comp)
        opt.addStretch(1)
        self.layout().addLayout(opt)
        self.sys_dir = _PathRow("系统目录", "/usr/local/share/icons", is_dir=True)
        self.sys_dir.edit.setText("/usr/local/share/icons")
        self.layout().addWidget(self.sys_dir)
        self.layout().addStretch(1)

    def collect(self):
        return {
            "src": self.src.text(),
            "out": self.out.text(),
            "layout": self.layout_sel.currentText(),
            "pfmt": self.pfmt.currentText(),
            "comp": self.comp.isChecked(),
            "sys_dir": self.sys_dir.text() or "/usr/local/share/icons",
        }

    def run_spec(self):
        from . import generate
        c = self.collect()
        return generate, dict(
            src=c["src"], out=c["out"], layout=c["layout"], comp=c["comp"],
            sys_dir=c["sys_dir"], pfmt=c["pfmt"], level=None,
        )


# ======================= 安装页 =======================
class InstallPage(BasePage):
    def __init__(self, parent=None):
        super().__init__("安装", "把光标主题目录或归档直接安装到本机制品目录。", parent)
        self.src = _PathRow("主题目录 / 归档", "主题目录或 .tar.gz/.zip", is_dir=False)
        self.layout().addWidget(self.src)
        self.layout().addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.layout_sel = ComboBox(self)
        self.layout_sel.addItems(["local", "bare"])
        row.addWidget(BodyLabel("布局"))
        row.addWidget(self.layout_sel)
        row.addStretch(1)
        self.layout().addLayout(row)
        # 目标
        self.t_local = RadioButton("当前用户 (~/.local/share/icons)", self)
        self.t_bare = RadioButton("当前用户 (~/.icons)", self)
        self.t_system = RadioButton("系统级 (/usr/local/share/icons)", self)
        self.t_custom = RadioButton("自定义父目录", self)
        self.t_local.setChecked(True)
        for b in (self.t_local, self.t_bare, self.t_system, self.t_custom):
            self.layout().addWidget(b)
        self.custom = _PathRow("自定义父目录", "", is_dir=True)
        self.custom.setEnabled(False)
        self.layout().addWidget(self.custom)
        self.t_custom.toggled.connect(self.custom.setEnabled)
        self.force = CheckBox("强制安装（跳过可写/平台检查）", self)
        self.layout().addWidget(self.force)
        self.layout().addStretch(1)

    def _target(self):
        if self.t_system.isChecked():
            return "system"
        if self.t_custom.isChecked():
            return "custom"
        if self.t_bare.isChecked():
            return "bare"
        return "local"

    def collect(self):
        tgt = self._target()
        install_path = None
        system_install = False
        sys_dir = "/usr/local/share/icons"
        layout = self.layout_sel.currentText()
        if tgt == "system":
            system_install = True
        elif tgt == "custom":
            install_path = self.custom.text() or None
        elif tgt == "bare":
            layout = "bare"
        else:
            layout = "local"
        return {
            "src": self.src.text(),
            "layout": layout,
            "install_path": install_path,
            "system_install": system_install,
            "sys_dir": sys_dir,
            "force_install": self.force.isChecked(),
        }

    def run_spec(self):
        from . import python_install
        c = self.collect()
        return python_install, dict(
            src=c["src"], layout=c["layout"], install_path=c["install_path"],
            system_install=c["system_install"], sys_dir=c["sys_dir"],
            argv_preview=[], force_install=c["force_install"],
        )


# ======================= 主窗口（Fluent）=======================

def _disp_w(ch: str) -> int:
    """字符显示宽度：CJK/全角算2列，其余算1列。"""
    import unicodedata
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _ellipsize_w(text: str, max_w: int) -> str:
    """按显示宽度截断，中段省略，保证不超过 max_w 列。"""
    if max_w <= 1:
        return "…"
    total = sum(_disp_w(c) for c in text)
    if total <= max_w:
        return text
    # 预留省略号2列，前后各分一半
    budget = max_w - 2
    head_w = budget // 2
    tail_w = budget - head_w
    def _take(s, want, reverse=False):
        acc, out = 0, []
        it = reversed(s) if reverse else s
        for c in it:
            w = _disp_w(c)
            if acc + w > want:
                break
            acc += w
            out.append(c)
        return "".join(reversed(out) if reverse else out)
    return _take(text, head_w) + "…" + _take(text, tail_w, reverse=True)


_PROGRESS_TITLE = {
    "package": "正在打包…",
    "generate": "正在生成脚本…",
    "install": "正在安装…",
}

if _FLUENT_OK:

    class MainWindow(FluentWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("xcur-gen")
            self.resize(1000, 680)
            self.thread = None
            self.worker = None
            self._build_pages()
            self._build_nav()
            self._build_bottom()
            self._setup_glass()
            self._setup_rounded()
            self._switch("package")

        def _setup_glass(self):
            """垫一层自绘毛玻璃背景（失败/关闭则纯色降级，不影响功能）。"""
            try:
                from . import glassbg
                self._glass = glassbg.make_glass(self)
                # 让内容区浮在玻璃之上：导航/stacked 半透明，透出模糊底
                if self._glass is not None:
                    self._glass.lower()
            except Exception:
                self._glass = None

        def _build_pages(self):
            self.pages = {
                "package": PackagePage(self),
                "generate": GeneratePage(self),
                "install": GeneratePage(self),  # placeholder，下面覆盖
            }
            self.pages["install"] = InstallPage(self)
            for k in ("package", "generate", "install"):
                self.pages[k].setObjectName(k)

        def _build_nav(self):
            self.addSubInterface(self.pages["package"], FIF.ZIP_FOLDER, "打包")
            self.addSubInterface(self.pages["generate"], FIF.CODE, "生成脚本")
            self.addSubInterface(self.pages["install"], FIF.DOWNLOAD, "安装",
                                 position=NavigationItemPosition.BOTTOM)

        def _build_bottom(self):
            """右下角按钮条（无日志框）+ 模态进度弹窗。"""
            self._build_bottom_bar()
            self._build_progress_dialog()

        def _build_bottom_bar(self):
            bar = QWidget(self)
            bar.setObjectName("xcurBottomBar")
            h = QHBoxLayout(bar)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(12)
            self.status = CaptionLabel("", bar)
            h.addWidget(self.status, 1)
            self.cancel_btn = PushButton("取消", bar)
            self.cancel_btn.clicked.connect(self._on_cancel)
            self.cancel_btn.setEnabled(False)
            self.run_btn = PrimaryPushButton("开始打包", bar)
            self.run_btn.clicked.connect(self._on_run)
            h.addWidget(self.cancel_btn, 0)
            h.addWidget(self.run_btn, 0)
            bar.setFixedHeight(34)
            self._bottom_bar = bar
            self._place_bottom_bar()

        def _place_bottom_bar(self):
            try:
                bar = self._bottom_bar
                nav_w = 300 if self.width() > 720 else 0
                bar.setFixedWidth(min(max(360, self.width() - nav_w - 48), 560))
                bar.move(nav_w + (self.width() - nav_w - bar.width()) // 2,
                         self.height() - bar.height() - 14)
                bar.raise_()
            except Exception:
                pass

        def _build_progress_dialog(self):
            """模态进度弹窗 + 灰遮罩。"""
            self.mask = QFrame(self)
            self.mask.setObjectName("xcurMask")
            self.mask.setStyleSheet("#xcurMask{background:rgba(0,0,0,0.35);border:none;}")
            self.mask.hide()

            self.dlg = QFrame(self)
            self.dlg.setObjectName("xcurProgressDialog")
            self.dlg.setFixedSize(420, 190)
            dv = QVBoxLayout(self.dlg)
            dv.setContentsMargins(24, 20, 24, 18)
            dv.setSpacing(10)
            self.dlg_title = SubtitleLabel("正在处理…", self.dlg)
            dv.addWidget(self.dlg_title)
            # 贝塞尔补间进度条（不瞬跳）
            self.progress = AnimatedProgressBar(self.dlg)
            self.progress.setFixedHeight(8)
            self.progress.setTextVisible(False)
            # 显示值每帧推进 → 同帧刷新百分比（不走 30ms 轮询，跟渲染帧对齐）
            self.progress.pctTick.connect(
                lambda v: self.pct_label.setText(f"{v}%"))
            dv.addWidget(self.progress)
            row = QHBoxLayout()
            row.setSpacing(8)
            self.pct_label = CaptionLabel("0%", self.dlg)
            self.size_label = CaptionLabel("", self.dlg)
            row.addWidget(self.pct_label, 0)
            row.addStretch(1)
            row.addWidget(self.size_label, 0)
            dv.addLayout(row)
            self.cur_file = BodyLabel("", self.dlg)
            self.cur_file.setWordWrap(True)
            dv.addWidget(self.cur_file, 1)
            h = QHBoxLayout()
            h.addStretch(1)
            dlg_cancel = PushButton("取消", self.dlg)
            dlg_cancel.clicked.connect(self._on_cancel)
            h.addWidget(dlg_cancel)
            dv.addLayout(h)
            self.dlg._opacity = QGraphicsOpacityEffect(self.dlg)
            self.dlg.setGraphicsEffect(self.dlg._opacity)
            self.dlg.hide()
            self._sync_overlays()

        def _sync_overlays(self):
            if hasattr(self, "mask") and self.mask is not None:
                self.mask.setGeometry(self.rect())
            if hasattr(self, "dlg") and self.dlg is not None and self.dlg.isVisible():
                r = self.rect()
                self.dlg.move(r.center().x() - self.dlg.width() // 2,
                              r.center().y() - self.dlg.height() // 2)

        def resizeEvent(self, e):
            super().resizeEvent(e)
            if hasattr(self, "_place_bottom_bar"):
                self._place_bottom_bar()
            self._sync_overlays()

        def moveEvent(self, e):
            super().moveEvent(e)
            self._sync_overlays()

        def _show_progress(self, title):
            self.dlg_title.setText(title)
            self.progress.finish_immediate() if hasattr(self.progress, "finish_immediate") else None
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.pct_label.setText("0%")
            self.size_label.setText("")
            try:
                self.progress._frames = 0
            except Exception:
                pass
            self._t0 = time.monotonic()
            self.cur_file.setText("")
            self.mask.show()
            self.mask.raise_()
            self.dlg.show()
            self.dlg.raise_()
            self._bottom_bar.raise_()
            self._sync_overlays()
            self._animate_dialog_in()

        def _animate_dialog_in(self):
            """弹窗淡入 + 从下往上移一点，用回过冲贝塞尔。"""
            try:
                self.dlg._opacity.setOpacity(0.0)
                r = self.rect()
                fx = r.center().x() - self.dlg.width() // 2
                fy = r.center().y() - self.dlg.height() // 2
                self.dlg.move(fx, fy + 14)
                a_op = QPropertyAnimation(self.dlg._opacity, b"opacity", self)
                a_op.setDuration(220)
                a_op.setStartValue(0.0)
                a_op.setEndValue(1.0)
                a_op.setEasingCurve(EASE_OUT)
                a_pos = QPropertyAnimation(self.dlg, b"pos", self)
                a_pos.setDuration(300)
                a_pos.setStartValue(self.dlg.pos())
                a_pos.setEndValue(__import__("sys").modules["PySide6"].QtCore.QPoint(fx, fy))
                a_pos.setEasingCurve(EASE_BACK)
                a_op.start()
                a_pos.start()
                self.dlg._a_op = a_op
                self.dlg._a_pos = a_pos
            except Exception:
                self.dlg._opacity.setOpacity(1.0)

        def _hide_progress(self):
            try:
                self.dlg.hide()
                self.mask.hide()
            except Exception:
                pass

        def _setup_rounded(self):
            """窗口圆角：Windows 走 DWM 原生；其他平台靠 KWin/合成器，失败静默。"""
            try:
                if sys.platform == "win32":
                    import ctypes
                    from ctypes import wintypes
                    pref = wintypes.DWORD(2)  # DWMWCP_ROUND
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        int(self.winId()), 33, ctypes.byref(pref), ctypes.sizeof(pref))
            except Exception:
                pass

        # ---- 导航切换 ----
        def _switch(self, key):
            self.stackedWidget.setCurrentWidget(self.pages[key])
            labels = {"package": "开始打包", "generate": "生成脚本", "install": "开始安装"}
            if hasattr(self, "run_btn"):
                self.run_btn.setText(labels.get(key, "运行"))


        # ---- 运行 ----
        def _on_run(self):
            if self.thread is not None:
                return
            page = self.stackedWidget.currentWidget()
            try:
                func, kwargs = page.run_spec()
            except NotImplementedError:
                return
            # 日志不进 GUI，照常输出到终端（Worker 不重定向 eprint）
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.pct_label.setText("0%")
            self.size_label.setText("")
            try:
                self.progress._frames = 0
            except Exception:
                pass
            self._t0 = time.monotonic()
            self.run_btn.setEnabled(False)
            self._show_progress(_PROGRESS_TITLE.get(
                getattr(page, "objectName", lambda: "")(), "正在处理…"))
            self.cancel_btn.setEnabled(True)
            self.thread = QThread(self)
            self.worker = Worker(func, kwargs)
            self.worker.moveToThread(self.thread)
            self.thread.started.connect(self.worker.run)
            self.worker.progress.connect(self._on_progress)
            self.worker.progress_size.connect(self._on_progress_size)
            self.worker.progress_size.connect(self._on_progress_size)
            self.worker.done.connect(self._on_done)
            self.thread.start()

        def _on_cancel(self):
            if self.worker:
                self.worker.cancel()
            self.cancel_btn.setEnabled(False)

        def _append_log(self, s):
            # GUI 不显示日志：一律走终端
            print(s, file=sys.stderr)

        def _on_progress(self, pct, cur):
            v = max(0, min(100, pct))
            # 只设目标值，AnimatedProgressBar 内部用 vsync+贝塞尔补间滑过去（不瞬跳、不重启）
            self.progress.setValue(v)
            if cur:
                name = str(cur).replace("\\", "/").split("/")[-1] or str(cur)
                # 按显示宽度截断（中文算2列），避免长路径撑坏弹窗
                name = _ellipsize_w(name, 34)
                self.cur_file.setText(name)
            # 百分比数字跟着显示值走：由进度条的 pctTick 信号驱动（与渲染同帧），
            # 不再用 30ms QTimer 轮询，也不再引用已移除的 _anim。
            self._sync_pct()

        def _on_progress_size(self, done, total):
            def human(b):
                if not b or b <= 0:
                    return ""
                v = float(b); u = "B"
                for u in ("B", "KB", "MB", "GB", "TB"):
                    if v < 1024 or u == "TB":
                        break
                    v /= 1024.0
                return f"{v:.0f} {u}" if u == "B" else f"{v:.1f} {u}"
            self._on_detail(human(done), human(total))

        def _sync_pct(self):
            try:
                self.pct_label.setText(f"{int(round(self.progress.value_now()))}%")
            except Exception:
                pass

        def _on_detail(self, done_h, total_h):
            if done_h and total_h:
                self.size_label.setText(f"{done_h} / {total_h}")
            elif done_h:
                self.size_label.setText(done_h)

        def _on_done(self, rc):
            try:
                import time as _tt
                print(f"[gui-perf] 进度帧数={getattr(self.progress,'_frames','?')} "
                      f"耗时={_tt.monotonic()-getattr(self,'_t0',_tt.monotonic()):.2f}s",
                      file=__import__('sys').stderr)
            except Exception:
                pass
            if rc == 0:
                self.progress.finish_immediate()
                self.pct_label.setText("100%")
            QTimer.singleShot(450 if rc == 0 else 120, self._hide_progress)
            if self.thread:
                self.thread.quit()
                self.thread.wait()
            self.thread = None
            self.worker = None
            self.run_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            self.status.setText({0: "完成", 130: "已取消"}.get(rc, f"失败（{rc}）"))
            if rc == 0:
                self._toast("完成", InfoBarPosition.TOP)
            elif rc == 130:
                self._toast("已取消", InfoBarPosition.TOP)
            else:
                self._toast(f"失败（返回码 {rc}）", InfoBarPosition.BOTTOM)

        def _toast(self, msg, pos):
            try:
                InfoBar.success("xcur-gen", msg, parent=self, position=pos,
                                duration=2500)
            except Exception:
                self.cur_file.setText(msg)

        def closeEvent(self, e):
            if self.thread:
                if self.worker:
                    self.worker.cancel()
                self.thread.quit()
                self.thread.wait()
            super().closeEvent(e)


# ======================= 入口 =======================
def run_gui(argv=None):
    """拉起 GUI。返回进程退出码（0 正常，130 Ctrl+C/中断）。"""
    if not _FLUENT_OK:
        # 缺依赖 = 运行环境问题，直接走 stderr + 非零退出（跟 CLI 一致）。
        # 绝不弹 GUI 框：弹窗会把“环境没装依赖”伪装成 GUI 正常运行，
        # 而且那个框不在主事件循环里，Ctrl+C 关不掉。
        print(
            "xcur-gen: GUI 需要 QFluentWidgets，但当前环境没装或导入失败。\n"
            f"  导入错误：{_FLUENT_ERR}\n"
            "  安装： pip install \"xcur-gen[gui]\"\n"
            "    或： pip install PySide6-Fluent-Widgets",
            file=sys.stderr,
        )
        return 2

    import signal
    from PySide6.QtCore import QSocketNotifier

    app = QApplication.instance() or QApplication(list(argv or []))
    app.setApplicationName("xcur-gen GUI")

    w = MainWindow()
    w.show()

    # ---- Ctrl+C：self-pipe 唤醒事件循环，主线程安全退出（返回 130）----
    _state = {"closing": False}
    _wakeup = {"r": None, "w": None, "notifier": None}
    _prev_sig = None
    _prev_wakeup_fd = -1

    def _do_quit():
        if _state["closing"]:
            return
        _state["closing"] = True
        try:
            from . import errors as _er
            _er.INTERRUPTED = True
        except Exception:
            pass
        try:
            w.close()
        except Exception:
            pass
        try:
            app.quit()
        except Exception:
            pass

    def _on_wakeup_read(*_a):
        r = _wakeup.get("r")
        if r is not None:
            try:
                while os.read(r, 1024):
                    pass
            except Exception:
                pass
        _do_quit()

    try:
        if os.name == "posix" and hasattr(os, "pipe"):
            r, wfd = os.pipe()
            _wakeup["r"], _wakeup["w"] = r, wfd
            try:
                os.set_blocking(r, False)
                os.set_blocking(wfd, False)
            except Exception:
                pass
            notifier = QSocketNotifier(r, QSocketNotifier.Read)
            notifier.activated.connect(_on_wakeup_read)
            _wakeup["notifier"] = notifier
            try:
                _prev_wakeup_fd = signal.set_wakeup_fd(wfd)
            except Exception:
                _prev_wakeup_fd = -1

        def _sigint_handler(_signum=None, _frame=None):
            # 只写字节，由 notifier 在主线程退出；这里不碰 Qt
            fd = _wakeup.get("w")
            if fd is not None:
                try:
                    os.write(fd, b"\x01")
                except Exception:
                    pass
        try:
            _prev_sig = signal.signal(signal.SIGINT, _sigint_handler)
        except (ValueError, OSError):
            _prev_sig = None
    except (ValueError, OSError):
        _prev_sig = None

    rc = 0
    try:
        rc = app.exec()
    except KeyboardInterrupt:
        _do_quit()
        rc = 130
    finally:
        if _prev_wakeup_fd != -1:
            try:
                signal.set_wakeup_fd(_prev_wakeup_fd)
            except Exception:
                pass
        if _prev_sig is not None:
            try:
                signal.signal(signal.SIGINT, _prev_sig)
            except Exception:
                pass
        n = _wakeup.get("notifier")
        if n is not None:
            try:
                n.setEnabled(False)
            except Exception:
                pass
        for key in ("r", "w"):
            fd = _wakeup.get(key)
            if fd is not None:
                try:
                    os.close(fd)
                except Exception:
                    pass
    return rc if rc else (130 if _state["closing"] else 0)
