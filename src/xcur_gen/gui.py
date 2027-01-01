#!/usr/bin/env python3
"""xcur-gen PySide6 GUI."""
from __future__ import annotations

from . import theme  # noqa: F401  统一样式守卫
# xcur_gen/gui.py — xcur-gen 的 PySide6 图形界面（pip install xcur-gen[gui] 后
# 通过命令 `xcur-gen --gui` 启动）。直接调用包内函数，不起 --json 子进程。
#
# 设计要点（按需求）：
#   * 用 PySide6
#   * 不起额外 --json 子进程：直接 import xcur_gen 里的函数并调用
#   * 侧边三个功能栏：打包 / 生成脚本 / 安装
#   * 只是给现有能力套一个 GUI
#
# 进度桥接：xcur-gen 的进度走 emit_json（stdout）+ eprint（stderr）。
#   这里通过临时替换 xcur_gen.OPT_JSON / OPT_FORCE_LOG，并把 emit_json、eprint
#   重定向到 Qt 信号，从而在“同进程直接调函数”的前提下拿到进度事件。
#   所有耗时操作放到工作线程，避免卡界面。

import sys
import os
import traceback
from pathlib import Path

# 确保能导入同目录的 xcur-gen.py（文件名带连字符，用 importlib 载入）
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton, QLineEdit,
    QFileDialog, QHBoxLayout, QVBoxLayout, QStackedWidget, QTextEdit,
    QCheckBox, QComboBox, QSpinBox, QGroupBox, QProgressBar, QSizePolicy,
    QMessageBox, QStyle, QListView, QAbstractItemView,
)
from PySide6.QtCore import QObject, QThread, Signal, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QColor, QPen, \
    QStandardItemModel, QStandardItem


# ======================= 工作线程：直接调函数 =======================
class Worker(QObject):
    """在线程里直接调用 xcur-gen 的函数，把进度/日志通过信号发回 UI。"""
    log = Signal(str)          # 人类可读日志（原 eprint）
    event = Signal(dict)       # JSON 事件（原 emit_json）
    finished = Signal(int)     # 返回码
    progress_ratio = Signal(float, str)  # 0~1, 说明文字

    def __init__(self, mode, params):
        super().__init__()
        self.mode = mode            # 'package' / 'generate' / 'install'
        self.params = params
        self._cancel = False
        self._mod = None

    def cancel(self):
        self._cancel = True
        # 触发 xcur-gen 的协作式中断标志（errors 模块持有全局态）
        try:
            import xcur_gen.errors as _e
            _e.INTERRUPTED = True
            self._mod = _e
        except Exception:
            pass

    def run(self):
        rc = 1
        try:
            import xcur_gen as mod
            import xcur_gen.progress as _pr
            import xcur_gen.errors as _er
            self._mod = mod

            # ---- 桥接：把 emit_json / eprint 重定向到信号 ----
            def _emit_json(obj):
                self.event.emit(obj if isinstance(obj, dict) else {"raw": str(obj)})
            def _eprint(*args, **kwargs):
                msg = " ".join(str(a) for a in args)
                self.log.emit(msg.rstrip("\n"))

            _pr.emit_json = mod.emit_json = _emit_json
            _pr.eprint = mod.eprint = _eprint
            # 打开 JSON 事件，让函数内部 emit_json 生效；同时 force_log 让 eprint 也发
            _pr.OPT_JSON = True
            _pr.OPT_FORCE_LOG = True
            _er.INTERRUPTED = False

            # 拦截 Progress 的进度回调，转成进度条信号
            self._patch_progress(mod)
            _orig_emit, _orig_eprint = _pr.emit_json, _pr.eprint

            # 安装信号处理器会注册 SIGINT/SIGPIPE，子线程里别动；
            # 只设置 INTERRUPTED 标志即可被协作式取消。

            if self.mode == 'package':
                rc = self._do_package(mod)
            elif self.mode == 'generate':
                rc = self._do_generate(mod)
            elif self.mode == 'install':
                rc = self._do_install(mod)
            else:
                self.log.emit(f"未知模式: {self.mode}")
                rc = 1
        except SystemExit as e:
            self.log.emit(f"退出 (exit {e.code})")
            self.finished.emit(e.code if isinstance(e.code, int) else 1)
        except Exception as e:
            self.log.emit("异常: " + str(e))
            self.log.emit(traceback.format_exc())
            rc = 1
        finally:
            try:
                _pr.emit_json = _orig_emit
                _pr.eprint = _orig_eprint
                _pr.set_output_flags(False, False)
                _er.reset_state()
            except Exception:
                pass
            self.finished.emit(rc if isinstance(rc, int) else 1)

    # ---------- 各模式直接调原函数 ----------
    def _do_package(self, mod):
        p = self.params
        return mod.package_theme(
            p['src'], p.get('package_dir', '.'),
            comp=p.get('comp', True),
            out_opt=p.get('out_opt'),
            pfmt=p.get('pfmt', 'tar.gz'),
            level=p.get('level'),
        )

    def _do_generate(self, mod):
        p = self.params
        out = p['out']
        if p.get('out_is_fd'):
            out = ('fd', p['out_fd'])
        rc = mod.generate(
            p['src'], out, p.get('layout', 'local'),
            p.get('comp', True), p.get('sys_dir', mod.SYSTEM_ICONS_DIR),
            pfmt=p.get('pfmt', 'tar.gz'), level=p.get('level'),
            force_install=p.get('force_install', False),
        )
        # 抠出归档（原 --out-archive）
        if rc not in (130,) and p.get('out_archive'):
            try:
                disp = mod._write_out_archive(out if not p.get('out_is_fd') else p['out'],
                                              p['out_archive'])
                self.log.emit(f"已抠出归档: {disp}")
            except Exception as e:
                self.log.emit(f"抠出归档失败: {e}")
        return rc

    def _do_install(self, mod):
        p = self.params
        return mod.python_install(
            p['src'], p.get('layout', 'local'),
            p.get('install_path'), p.get('system_install', False),
            p.get('sys_dir', mod.SYSTEM_ICONS_DIR),
            p.get('argv_preview', []),
            force_install=p.get('force_install', False),
        )

    # ---------- 进度条桥接 ----------
    def _patch_progress(self, mod):
        """包裹 mod.Progress 的 completed/set_total/finish，转成进度信号。"""
        orig_init = mod.Progress.__init__
        orig_set_total = mod.Progress.set_total
        orig_completed = mod.Progress.completed
        orig_discovered = mod.Progress.discovered
        orig_finish = mod.Progress.finish

        def init(self2, interactive):
            self2._gui_total = 0
            self2._gui_done = 0
            orig_init(self2, interactive)

        def set_total(self2, total):
            self2._gui_total = total or 0
            orig_set_total(self2, total)

        def discovered(self2, n, size):
            orig_discovered(self2, n, size)
            self._emit_ratio(self2, n)

        def completed(self2, n, size):
            self2._gui_done += (size or 0)
            orig_completed(self2, n, size)
            self._emit_ratio(self2, n)

        def finish(self2):
            orig_finish(self2)
            self.progress_ratio.emit(1.0, "完成")

        mod.Progress.__init__ = init
        mod.Progress.set_total = set_total
        mod.Progress.discovered = discovered
        mod.Progress.completed = completed
        mod.Progress.finish = finish

    def _emit_ratio(self, prog, name):
        total = getattr(prog, '_gui_total', 0)
        done = getattr(prog, '_gui_done', 0)
        ratio = min(1.0, done / total) if total > 0 else 0.0
        self.progress_ratio.emit(ratio, str(name))


# ======================= 侧边栏按钮 =======================
class SideBar(QListView):
    """KDE 设置中心风格侧栏导航（QListView 单选）。

    原生平台：零 QSS —— Breeze 全权绘制，选中项天然整行 highlight 填充
    （就像系统设置中心），不是“只有边框一蓝”的按钮态。
    可勾选 QPushButton 在 Breeze 下是“按下按钮”外观，跟设置中心不一致，故弃用。
    """

    def __init__(self, items, on_pick):
        super().__init__()
        self._on_pick = on_pick
        self._keys = [k for k, _ in items]
        model = QStandardItemModel(self)
        for _key, text in items:
            it = QStandardItem(text)
            it.setEditable(False)
            it.setSelectable(True)
            model.appendRow(it)
        self.setModel(model)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setCurrentIndex(model.index(0, 0))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        from . import theme
        if not theme.is_native_platform():
            # 仅 Win/Mac 兜底：Fusion 下没有 Breeze 行高亮，补一点 QSS
            t = theme.TOKENS
            self.setStyleSheet(
                f"QListView {{ background:{t['surface']}; border:none; font-size:14px; }} "
                f"QListView::item {{ padding:12px 16px; }} "
                f"QListView::item:selected {{ background:{t['accent']}; "
                f"color:{t['accent_text']}; }}"
            )
        self.selectionModel().currentChanged.connect(self._changed)

    def _changed(self, cur, _prev):
        if cur.isValid():
            self._on_pick(self._keys[cur.row()])

    def select_key(self, key):
        if key in self._keys:
            self.setCurrentIndex(self.model().index(self._keys.index(key), 0))


# ======================= 各功能页 =======================
class BasePage(QWidget):
    def __init__(self, title, desc):
        super().__init__()
        self.title = title
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 12)
        lay.setSpacing(10)
        from . import theme
        native = theme.is_native_platform()
        t = theme.TOKENS
        h = QLabel(title)
        theme.set_style(h,
            "font-size: 20px; font-weight: bold;"
            + ("" if native else f" color:{t['accent']};")
        )
        d = QLabel(desc)
        d.setWordWrap(True)
        theme.set_style(d,
            "font-size: 12px;"
            + ("" if native else f" color:{t['text_dim']};")
        )
        lay.addWidget(h)
        lay.addWidget(d)
        lay.addSpacing(6)

    # ---------- 复用控件工厂 ----------
    def _path_row(self, label, placeholder, is_dir=False, browse=True):
        row = QHBoxLayout()
        from . import theme
        lab = QLabel(label)
        lab.setFixedWidth(96)
        if not theme.is_native_platform():
            theme.set_style(lab,f"color:{theme.TOKENS['text']};")
        ed = QLineEdit()
        ed.setPlaceholderText(placeholder)
        theme.set_style(ed,self._input_style())
        row.addWidget(lab)
        row.addWidget(ed, 1)
        btn = None
        if browse:
            btn = QPushButton("浏览")
            btn.setCursor(Qt.PointingHandCursor)
            theme.set_style(btn,self._btn_style())
            if is_dir:
                btn.clicked.connect(lambda: self._pick_dir(ed))
            else:
                btn.clicked.connect(lambda: self._pick_file(ed))
            row.addWidget(btn)
        return row, ed

    def _input_style(self):
        from . import theme
        if theme.is_native_platform():
            # 跟随系统：不硬编码背景/边框，用系统输入框外观
            return ""
        t = theme.TOKENS
        return (f"QLineEdit {{ background:{t['base']}; color:{t['text']}; "
                f"border:1px solid {t['border']}; border-radius:6px; padding:6px 8px; }} "
                f"QLineEdit:focus {{ border-color:{t['accent']}; }}")

    def _btn_style(self):
        from . import theme
        if theme.is_native_platform():
            return ""
        t = theme.TOKENS
        return (f"QPushButton {{ background:{t['surface']}; color:{t['text']}; "
                f"border:1px solid {t['border']}; border-radius:6px; padding:6px 14px; }} "
                f"QPushButton:hover {{ border-color:{t['accent']}; }}")

    def _pick_dir(self, ed):
        d = native_file_dialog("dir", self, "选择目录", ed.text() or str(Path.home()))
        if d:
            ed.setText(d)

    def _pick_file(self, ed):
        f = native_file_dialog("open", self, "选择文件", ed.text() or str(Path.home()))
        if f:
            ed.setText(f)

    def _pick_save(self, ed, filt):
        f = native_file_dialog("save", self, "保存为", ed.text() or str(Path.home()), filt=filt)
        if f:
            ed.setText(f)


class PackagePage(BasePage):
    def __init__(self):
        super().__init__("📦 打包", "把光标主题目录打成桌面可识别的图标主题归档（顶层单目录=主题名，含 cursors/ + index.theme）。对应 --package。")
        r1, self.src = self._path_row("主题目录", "含 cursors/ 与 index.theme 的目录", is_dir=True)
        r2, self.out = self._path_row("输出文件", "留空=输出目录/<主题名>.tar.gz", browse=False)
        r3, self.pdir = self._path_row("输出目录", "默认当前目录（未指定输出文件时用）", is_dir=True)
        # 选项行
        opt = QHBoxLayout()
        self.fmt = QComboBox(); self.fmt.addItems(["tar.gz", "tar", "tar.xz", "tar.bz2", "zip"])
        theme.set_style(self.fmt,self._input_style())
        self.level = QSpinBox(); self.level.setRange(-1, 9); self.level.setValue(-1)
        self.level.setSpecialValueText("默认")
        self.level.setToolTip("压缩级别 0-9，-1=默认")
        theme.set_style(self.level,self._input_style())
        self.comp = QCheckBox("压缩"); self.comp.setChecked(True)
        theme.set_style(self.comp,"color:{t_text};")
        opt.addWidget(QLabel("格式")); opt.addWidget(self.fmt)
        opt.addSpacing(12)
        opt.addWidget(QLabel("级别")); opt.addWidget(self.level)
        opt.addSpacing(12)
        opt.addWidget(self.comp)
        opt.addStretch(1)
        for w in (QLabel("格式"), QLabel("级别")):
            theme.set_style(w,"color:{t_dim};")
        self.layout().addLayout(r1)
        self.layout().addLayout(r2)
        self.layout().addLayout(r3)
        self.layout().addLayout(opt)
        self.layout().addStretch(1)

    def collect(self):
        return {
            'src': self.src.text().strip(),
            'out_opt': self.out.text().strip() or None,
            'package_dir': self.pdir.text().strip() or '.',
            'pfmt': self.fmt.currentText(),
            'comp': self.comp.isChecked(),
            'level': None if self.level.value() == -1 else self.level.value(),
        }


class GeneratePage(BasePage):
    def __init__(self):
        super().__init__("📜 生成脚本", "生成自包含 bash 安装器（内嵌 payload）。对应 xcur-gen.py <主题目录> -o <脚本>。")
        r1, self.src = self._path_row("主题目录", "含 cursors/ 与 index.theme 的目录", is_dir=True)
        r2, self.out = self._path_row("输出脚本", "如 ./installer.sh", browse=False)
        rb = QHBoxLayout()
        self.out_btn = QPushButton("保存为")
        theme.set_style(self.out_btn,self._btn_style()); self.out_btn.setCursor(Qt.PointingHandCursor)
        self.out_btn.clicked.connect(lambda: self._pick_save(self.out, "Shell 脚本 (*.sh);;所有文件 (*)"))
        rb.addWidget(QLabel("")); rb.addWidget(self.out, 1); rb.addWidget(self.out_btn)
        r3, self.out_arch = self._path_row("抠出归档", "可选：--out-archive，把内嵌归档另存一份", browse=False)
        # 选项
        opt = QHBoxLayout()
        self.layout_sel = QComboBox(); self.layout_sel.addItems(["local", "bare"])
        theme.set_style(self.layout_sel,self._input_style())
        self.pfmt = QComboBox(); self.pfmt.addItems(["tar.gz", "tar", "tar.xz", "tar.bz2", "zip"])
        theme.set_style(self.pfmt,self._input_style())
        self.comp = QCheckBox("压缩"); self.comp.setChecked(True); theme.set_style(self.comp,"color:{t_text};")
        self.sys_install = QCheckBox("系统安装"); theme.set_style(self.sys_install,"color:{t_text};")
        self.force = QCheckBox("强制安装"); theme.set_style(self.force,"color:{t_text};")
        self.sys_dir = QLineEdit("/usr/local/share/icons"); theme.set_style(self.sys_dir,self._input_style())
        self.install_path = QLineEdit(); self.install_path.setPlaceholderText("--install-path（可选）")
        theme.set_style(self.install_path,self._input_style())
        for t, w in [("布局", self.layout_sel), ("载荷格式", self.pfmt)]:
            lab = QLabel(t); theme.set_style(lab,"color:{t_dim};")
            opt.addWidget(lab); opt.addWidget(w)
        opt.addWidget(self.comp); opt.addWidget(self.sys_install); opt.addWidget(self.force)
        opt.addStretch(1)
        opt2 = QHBoxLayout()
        l1 = QLabel("系统目录"); theme.set_style(l1,"color:{t_dim};")
        opt2.addWidget(l1); opt2.addWidget(self.sys_dir)
        opt2.addWidget(self.install_path, 1)
        self.layout().addLayout(r1)
        self.layout().addLayout(rb)
        self.layout().addLayout(r3)
        self.layout().addLayout(opt)
        self.layout().addLayout(opt2)
        self.layout().addStretch(1)

    def collect(self):
        return {
            'src': self.src.text().strip(),
            'out': self.out.text().strip(),
            'out_archive': self.out_arch.text().strip() or None,
            'layout': self.layout_sel.currentText(),
            'pfmt': self.pfmt.currentText(),
            'comp': self.comp.isChecked(),
            'sys_dir': self.sys_dir.text().strip() or '/usr/local/share/icons',
            'system_install': self.sys_install.isChecked(),
            'force_install': self.force.isChecked(),
            'install_path': self.install_path.text().strip() or None,
        }


class InstallPage(BasePage):
    def __init__(self):
        super().__init__("💾 安装", "直接把主题目录或已处理好的归档安装到目标位置。对应 --install。")
        r1, self.src = self._path_row("主题目录/归档", "主题目录或 tar.gz/zip 等归档", is_dir=False)
        # 目标选择
        grp = QGroupBox("安装目标")
        theme.set_style(grp,"QGroupBox { color:{t_text}; border:1px solid {t_border}; border-radius:6px; margin-top:8px; padding-top:8px; }")
        v = QVBoxLayout(grp)
        self.target_local = QPushButton("当前用户 (~/.local/share/icons)")
        self.target_bare = QPushButton("当前用户 (~/.icons)")
        self.target_system = QPushButton("系统级 (/usr/local/share/icons)")
        self.target_custom = QPushButton("自定义父目录")
        self.target = 'local'
        self.custom_path = QLineEdit(); self.custom_path.setPlaceholderText("自定义父目录 DIR（DEST=DIR/<主题>）")
        theme.set_style(self.custom_path,self._input_style()); self.custom_path.setEnabled(False)
        self.custom_btn = QPushButton("浏览"); theme.set_style(self.custom_btn,self._btn_style())
        self.custom_btn.clicked.connect(lambda: self._pick_dir(self.custom_path)); self.custom_btn.setEnabled(False)
        for b, key in [(self.target_local, 'local'), (self.target_bare, 'bare'),
                       (self.target_system, 'system'), (self.target_custom, 'custom')]:
            b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
            theme.set_style(b,self._radio_style())
            b.clicked.connect(lambda _=False, k=key: self._pick_target(k))
            v.addWidget(b)
        row = QHBoxLayout(); row.addWidget(self.custom_path, 1); row.addWidget(self.custom_btn)
        v.addLayout(row)
        self._pick_target('local')
        # 选项
        opt = QHBoxLayout()
        self.layout_sel = QComboBox(); self.layout_sel.addItems(["local", "bare"])
        theme.set_style(self.layout_sel,self._input_style())
        self.force = QCheckBox("强制安装(非Linux)"); theme.set_style(self.force,"color:{t_text};")
        self.sys_dir = QLineEdit("/usr/local/share/icons"); theme.set_style(self.sys_dir,self._input_style())
        l1 = QLabel("布局"); theme.set_style(l1,"color:{t_dim};")
        l2 = QLabel("系统目录"); theme.set_style(l2,"color:{t_dim};")
        opt.addWidget(l1); opt.addWidget(self.layout_sel)
        opt.addWidget(self.force); opt.addSpacing(8)
        opt.addWidget(l2); opt.addWidget(self.sys_dir, 1)
        self.layout().addLayout(r1)
        self.layout().addWidget(grp)
        self.layout().addLayout(opt)
        self.layout().addStretch(1)

    def _radio_style(self):
        return ("QPushButton { text-align:left; padding:6px 12px; border:1px solid {t_border}; "
                "border-radius:6px; background:{t_base}; color:{t_text}; } "
                "QPushButton:checked { border-color:{t_accent}; color:{t_accent}; background:{t_window}; } "
                "QPushButton:hover { background:{t_surface}; }")

    def _pick_target(self, key):
        self.target = key
        for b, k in [(self.target_local, 'local'), (self.target_bare, 'bare'),
                     (self.target_system, 'system'), (self.target_custom, 'custom')]:
            b.setChecked(k == key)
        custom = key == 'custom'
        self.custom_path.setEnabled(custom)
        self.custom_btn.setEnabled(custom)

    def collect(self):
        install_path = None
        system_install = False
        if self.target == 'system':
            system_install = True
        elif self.target == 'custom':
            install_path = self.custom_path.text().strip() or None
        return {
            'src': self.src.text().strip(),
            'layout': self.layout_sel.currentText(),
            'install_path': install_path,
            'system_install': system_install,
            'sys_dir': self.sys_dir.text().strip() or '/usr/local/share/icons',
            'force_install': self.force.isChecked(),
            'argv_preview': [],
        }


# ======================= 主窗口 =======================
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("xcur-gen GUI")
        self.resize(960, 640)
        self.thread = None
        self.worker = None
        self._build()
        self._apply_theme()

    def _apply_theme(self):
        from . import theme
        if theme.is_native_platform():
            # Linux/其他：跟随系统 Qt 主题，不铺全局深色 QSS。
            # 只设一个中性字体族，避免硬编码背景色破坏原生观感。
            theme.set_style(self,
                'QMainWindow, QWidget { font-family:"WenQuanYi Micro Hei",'
                '"Microsoft YaHei","PingFang SC",sans-serif; }'
            )
            return
        # Windows / macOS：Fusion + Breeze 浅色（token 驱动）
        t = theme.TOKENS
        theme.set_style(self,f"""
            QMainWindow, QWidget {{ background:{t['window']}; color:{t['text']};
                font-family:"Microsoft YaHei","PingFang SC","WenQuanYi Micro Hei",sans-serif; }}
            QTextEdit {{ background:{t['mono_bg']}; color:{t['mono_fg']};
                border:1px solid {t['border']}; border-radius:6px;
                font-family:monospace; font-size:12px; }}
            QProgressBar {{ background:{t['base']}; border:1px solid {t['border']};
                border-radius:6px; text-align:center; color:{t['text']}; }}
            QProgressBar::chunk {{ background:{t['progress_chunk']}; border-radius:5px; }}
            QComboBox {{ background:{t['base']}; color:{t['text']};
                border:1px solid {t['border']}; border-radius:6px; padding:4px 8px; }}
            QComboBox::drop-down {{ border:none; }}
            QSpinBox, QLineEdit {{ background:{t['base']}; }}
            QScrollBar {{ background:{t['base']}; }}
        """)

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 侧边栏 ----
        from . import theme
        native = theme.is_native_platform()
        t = theme.TOKENS
        side = QFrame()
        side.setFixedWidth(180)
        if native:
            # 跟随系统：侧栏用调色板 window 底色 + 细边框，不硬编码深色
            theme.set_style(side,
                "QFrame { background:palette(window); "
                "border-right:1px solid palette(mid); }"
            )
        else:
            theme.set_style(side,
                f"QFrame {{ background:{t['surface']}; "
                f"border-right:1px solid {t['border']}; }}"
            )
        sv = QVBoxLayout(side)
        sv.setContentsMargins(10, 16, 10, 16)
        sv.setSpacing(8)
        logo = QLabel("xcur-gen")
        theme.set_style(logo,
            "font-size:16px; font-weight:bold; padding:0 8px;"
            + ("" if native else f"color:{t['accent']};")
        )
        sv.addWidget(logo)
        sub = QLabel("光标主题工具")
        theme.set_style(sub,
            "font-size:11px; padding:0 8px;"
            + (f"color:{t['text_dim']};" if not native else "")
        )
        sv.addWidget(sub)
        sv.addSpacing(12)
        self.sidebar = SideBar(
            [("package", "  📦  打包"), ("generate", "  📜  生成脚本"),
             ("install", "  💾  安装")],
            on_pick=self._switch,
        )
        sv.addWidget(self.sidebar, 1)
        sv.addStretch(1)
        # 关于
        about = QLabel("PySide6 · 直接调函数\n无额外子进程")
        theme.set_style(about,
            "font-size:10px; padding:0 8px;"
            + (f"color:{t['text_faint']};" if not native else "")
        )
        sv.addWidget(about)
        root.addWidget(side)

        # ---- 右侧：页面 + 底部日志/进度 ----
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        self.stack = QStackedWidget()
        self.pages = {
            'package': PackagePage(),
            'generate': GeneratePage(),
            'install': InstallPage(),
        }
        for k in ('package', 'generate', 'install'):
            self.stack.addWidget(self.pages[k])
        rv.addWidget(self.stack, 1)

        # 进度 + 日志区
        bottom = QFrame()
        theme.set_style(bottom,"QFrame { background:{t_surface}; border-top:1px solid {t_border}; }")
        bv = QVBoxLayout(bottom)
        bv.setContentsMargins(16, 8, 16, 10)
        bv.setSpacing(6)
        # 进度条 + 运行按钮行
        ctrl = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.progress.setFormat("%p%")
        self.progress.setTextVisible(True)
        self.cur_file = QLabel("")
        theme.set_style(self.cur_file,"color:{t_dim}; font-size:11px;")
        self.cur_file.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.run_btn = QPushButton("▶ 运行")
        self.run_btn.setCursor(Qt.PointingHandCursor)
        theme.set_style(self.run_btn,
            "QPushButton { background:{t_accent}; color:{t_base}; font-weight:bold; "
            "border:none; border-radius:6px; padding:8px 22px; } "
            "QPushButton:hover { background:{t_accent_hover}; } "
            "QPushButton:disabled { background:{t_border}; color:{t_faint}; }")
        self.run_btn.clicked.connect(self._run)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        theme.set_style(self.cancel_btn,self.pages['package']._btn_style())
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.setEnabled(False)
        ctrl.addWidget(self.progress, 2)
        ctrl.addWidget(self.cur_file, 3)
        ctrl.addWidget(self.run_btn)
        ctrl.addWidget(self.cancel_btn)
        bv.addLayout(ctrl)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(150)
        bv.addWidget(self.log_view)
        rv.addWidget(bottom)
        root.addWidget(right, 1)

        self._switch('package')

    def _switch(self, key):
        if hasattr(self, "sidebar"):
            self.sidebar.select_key(key)
        self.stack.setCurrentWidget(self.pages[key])

    # ---------- 运行 ----------
    def _run(self):
        if self.thread is not None:
            return
        page = self.stack.currentWidget()
        params = page.collect()
        # 基础校验
        if not params.get('src'):
            QMessageBox.warning(self, "提示", "请先选择源（主题目录/归档）。")
            return
        mode = {PackagePage: 'package', GeneratePage: 'generate', InstallPage: 'install'}[type(page)]
        if mode == 'generate' and not params.get('out'):
            QMessageBox.warning(self, "提示", "请指定输出脚本（-o）。")
            return
        self.log_view.clear()
        self.progress.setValue(0)
        self.cur_file.setText("")
        self._set_running(True)

        self.thread = QThread()
        self.worker = Worker(mode, params)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self._on_log)
        self.worker.event.connect(self._on_event)
        self.worker.progress_ratio.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        self.thread.start()

    def _cancel(self):
        if self.worker:
            self.worker.cancel()
            self._on_log("⚠ 正在取消（等待当前文件写完）...")
            self.cancel_btn.setEnabled(False)

    def _set_running(self, running):
        self.run_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)

    def _on_log(self, msg):
        self.log_view.append(msg)

    def _on_event(self, obj):
        # 关键事件给个简短提示
        ev = obj.get('event')
        if ev == 'installed':
            self._on_log(f"✔ 已安装 -> {obj.get('dest')}")
        elif ev == 'package':
            self._on_log(f"✔ 已打包 -> {obj.get('output')} ({obj.get('size')} bytes)")
        elif ev == 'result':
            self._on_log(f"✔ 已生成 -> {obj.get('output')}  sha256={obj.get('sha256')}")
        elif ev == 'error':
            self._on_log(f"✘ 错误: {obj.get('message')}")
        elif ev == 'wincur_converted':
            self._on_log(f"✔ wincur 转换 {obj.get('cursor_count')} 个光标")

    def _on_progress(self, ratio, name):
        self.progress.setValue(int(max(0.0, min(1.0, ratio)) * 100))
        if name:
            self.cur_file.setText(name)

    def _on_finished(self, rc):
        self._on_log(f"—— 结束（返回码 {rc}）——")
        if rc == 0:
            self.progress.setValue(100)
        self._set_running(False)
        if self.thread:
            self.thread.quit()
            self.thread.wait()
            self.thread = None
            self.worker = None


def run_gui(argv=None):
    """前台运行 GUI，阻塞直到窗口关闭，返回退出码。

    由 ``xcur-gen --gui`` 同进程调用，不另起子进程。

    样式策略：Linux/其他平台跟随系统 Qt 主题（不干预）；
    Windows/macOS 用 Fusion + Breeze 浅色兜底。见 theme.py。

    Ctrl+C 行为：终端里按 Ctrl+C 会**退出程序（等同关窗）**，且不打印堆栈。
    Qt 的 ``app.exec()`` 会接管 SIGINT，Python 的 try/except KeyboardInterrupt
    基本抓不到，因此这里显式装一个 SIGINT 处理器：把 Ctrl+C 转成“请求关闭窗口”，
    让事件循环正常收尾（走 closeEvent / 清理逻辑），返回码 130。
    """
    import os
    import signal
    from . import theme
    app = QApplication.instance() or QApplication(list(argv or []))
    app.setApplicationName("xcur-gen GUI")
    # 平台样式：原生平台不动，Win/Mac 兜底浅色
    theme.apply_app_style(app)
    # 文件对话框：强制优先系统原生（KDE=Breeze / GNOME=Gtk / Win / mac），
    # 绝不退化成 Qt 自绘的 QFileDialog（那个看着像“手搓”）。
    try:
        from PySide6.QtCore import Qt
        app.setAttribute(Qt.AA_DontUseNativeDialogs, False)
    except Exception:
        pass
    w = MainWindow()
    w.show()

    # ---- Ctrl+C -> 立即退出 ----
    # 坑（之前“要点一下才退”的根因）：
    #   Qt 事件循环跑在 C++ 里，Python 的 SIGINT 处理器只有解释器跑字节码时才执行；
    #   事件循环阻塞在 poll 时不跑 Python，所以单靠 signal.signal() 处理器里调
    #   app.quit() 不生效——而且 app.quit() 不是 async-signal-safe，在信号处理器
    #   里调 C++ Qt 属未定义行为，往往要等下次事件才被调度进去（=“点一下才退”）。
    # 正确做法（Qt 官方 unix-signals + CPython set_wakeup_fd）：
    #   信号处理器里【只写 1 字节】到一个 socketpair/pipe，绝不碰 Qt；
    #   把这 fd 交给 QSocketNotifier，事件循环被内核唤醒后在【主线程】安全退出。
    #   同时用 signal.set_wakeup_fd 让 CPython 底层信号也自动写同一 fd，
    #   双保险，唤醒即时、无需轮询定时器。
    _prev_sig = None
    _prev_wakeup_fd = -1
    _state = {"closing": False}
    _wakeup = {"r": None, "w": None, "notifier": None, "timer": None}

    def _do_quit():
        """主线程安全退出（由 QSocketNotifier 触发，绝不在信号处理器里调）。"""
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
        # 排干字节，避免 notifier 反复触发
        r = _wakeup.get("r")
        if r is not None:
            try:
                while True:
                    chunk = os.read(r, 1024)
                    if not chunk:
                        break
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
            from PySide6.QtCore import QSocketNotifier
            notifier = QSocketNotifier(r, QSocketNotifier.Read)
            notifier.activated.connect(_on_wakeup_read)
            _wakeup["notifier"] = notifier  # 持有引用防 GC
            # 让 CPython 底层 C 信号处理器收到信号时自动写这个 fd（即时唤醒）
            try:
                _prev_wakeup_fd = signal.set_wakeup_fd(wfd)
            except Exception:
                _prev_wakeup_fd = -1

        # Python 级处理器：只置标志（不用它碰 Qt；真正退出交给 notifier）
        def _sigint_handler(_signum=None, _frame=None):
            _state["closing"] = _state["closing"]  # no-op，占位
        try:
            _prev_sig = signal.signal(signal.SIGINT, _sigint_handler)
        except (ValueError, OSError):
            _prev_sig = None

        # 非 posix（Windows）：没有可靠的自管道，退化用 QTimer 轮询让解释器跑
        if not (os.name == "posix" and hasattr(os, "pipe")):
            from PySide6.QtCore import QTimer
            t = QTimer()
            t.setInterval(100)
            t.timeout.connect(lambda: None)
            t.start()
            _wakeup["timer"] = t
    except (ValueError, OSError):
        _prev_sig = None

    def _on_about_to_quit():
        try:
            from . import errors as _er
            if _state["closing"]:
                _er.INTERRUPTED = True
        except Exception:
            pass

    try:
        app.aboutToQuit.connect(_on_about_to_quit)
    except Exception:
        pass

    rc = 0
    try:
        rc = app.exec()
    except KeyboardInterrupt:
        _do_quit()
        rc = 130
    finally:
        # 恢复 wakeup fd 与信号处理器，避免污染同进程后续代码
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
    # Ctrl+C 触发的退出统一用 130（符合约定：128+SIGINT）
    return 130 if _state["closing"] else rc


def main():
    """兼容旧入口；现在统一走 ``xcur-gen --gui``。"""
    raise SystemExit(run_gui(sys.argv[1:]))


if __name__ == "__main__":
    main()
