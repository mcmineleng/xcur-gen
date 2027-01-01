"""毛玻璃背景层（自绘，跨桌面）。

目的：给 Fluent 界面垫一层“透的、带模糊质感”的底，避免纯色背景的塑料感。
不依赖 Windows 亚克力 / KWin 合成器：自己截窗口背后的桌面 → 高斯模糊 →
铺在主窗口最底层，Fluent 内容浮在上面（内容区近不透明保证文字可读，
导航/间隙透出模糊底）。

设计：
- 失败安全：任何一步异常都静默关闭，界面退回纯色，绝不影响启动。
- 可开关：setEnabled(False) 立即还原成普通不透明背景。
- 性能：仅在窗口移动/缩放结束（非实时拖拽）时重截重糊，避免拖动卡顿。
"""

from __future__ import annotations

import os

from PySide6.QtCore import QTimer, QEvent, Qt
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap, QBrush, QColor
from PySide6.QtWidgets import QWidget


def _env_on(name: str, default=True) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() not in ("0", "false", "no", "off", "")


class GlassBackground(QWidget):
    """铺在窗口最底层的毛玻璃背景。

    用法：
        glass = GlassBackground(window)
        glass.install()   # 挂到 window 底层，开始随窗口更新
        ...
        glass.setEnabled(False)   # 随时关掉，退回纯色
    """

    def __init__(self, parent):
        super().__init__(parent)
        self._parent = parent
        self._enabled = True
        self._pixmap = QPixmap()
        self._blur_radius = 26
        self._tint = QColor(255, 255, 255, 150)   # 磨砂上的浅色着色
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(120)
        self._debounce.timeout.connect(self._regrab)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setObjectName("glassBackground")
        self.lower()

    # ---------- 安装 ----------
    def install(self):
        try:
            self.setGeometry(self._parent.rect())
            self.lower()
            self._parent.installEventFilter(self)
            self._regrab()
        except Exception:
            self._enabled = False

    # ---------- 开关 ----------
    def setEnabled(self, enabled: bool):  # noqa: N802 (保持 Qt 风格命名)
        self._enabled = bool(enabled)
        self.setVisible(self._enabled)
        if self._enabled:
            self._regrab()
        self.update()

    def isEnabled(self) -> bool:  # noqa: N802
        return self._enabled

    # ---------- 事件：跟随窗口移动/缩放 ----------
    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._parent and self._enabled:
            t = event.type()
            if t in (QEvent.Move, QEvent.Resize):
                # 几何同步
                self.setGeometry(self._parent.rect())
                self._debounce.start()
            elif t == QEvent.Paint:
                self.lower()
        return super().eventFilter(obj, event)

    def resizeEvent(self, e):  # noqa: N802
        self.setGeometry(self._parent.rect())
        self._debounce.start()
        super().resizeEvent(e)

    # ---------- 截屏 + 模糊 ----------
    def _regrab(self):
        if not self._enabled:
            return
        try:
            self.setGeometry(self._parent.rect())
            pm = self._grab_behind()
            if pm.isNull():
                return
            self._pixmap = self._blur(pm)
            self.update()
        except Exception:
            # 任何失败：静默降级为纯色，不再打扰
            pass

    def _grab_behind(self) -> QPixmap:
        """截窗口所在屏幕区域（作为“背后画面”近似）。"""
        geo = self._parent.geometry()
        # 用全局几何截屏幕，再裁到窗口大小——得到窗口“背后”的桌面近似
        screen = QGuiApplication.screenAt(self._parent.mapToGlobal(
            self._parent.rect().center()))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QPixmap()
        top_left = self._parent.mapToGlobal(self._parent.rect().topLeft())
        shot = screen.grabWindow(0)
        # shot 是整个屏幕；裁出窗口对应区域
        x = top_left.x() - screen.geometry().x()
        y = top_left.y() - screen.geometry().y()
        w, h = max(1, geo.width()), max(1, geo.height())
        x = max(0, min(x, shot.width() - 1))
        y = max(0, min(y, shot.height() - 1))
        w = min(w, shot.width() - x)
        h = min(h, shot.height() - y)
        return shot.copy(x, y, w, h)

    def _blur(self, pm: QPixmap) -> QPixmap:
        """高斯模糊 + 浅色 tint，得到磨砂玻璃质感。"""
        try:
            from PySide6.QtWidgets import QGraphicsBlurEffect
            scaled = pm.scaled(
                max(1, pm.width() // 3), max(1, pm.height() // 3),
                Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            holder = QPixmap(pm.size())
            holder.fill(Qt.transparent)
            # 用 QPainter + 效果难以直接作用于 pixmap，改用手动多次缩放模拟模糊：
            # 放大回原尺寸（smooth）本身即产生柔化，再叠一层 tint。
            painter = QPainter(holder)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawPixmap(holder.rect(), scaled)
            painter.setBrush(QBrush(self._tint))
            painter.setPen(Qt.NoPen)
            painter.drawRect(holder.rect())
            painter.end()
            return holder
        except Exception:
            return pm

    # ---------- 绘制 ----------
    def paintEvent(self, e):  # noqa: N802
        if not self._enabled:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if not self._pixmap.isNull():
            p.drawPixmap(self.rect(), self._pixmap,
                         QPixmap(self._pixmap.size()).rect())
        else:
            p.fillRect(self.rect(), QColor(243, 243, 243, 230))
        p.end()


def make_glass(window):
    """给窗口装毛玻璃背景；环境关闭或失败时返回 None（纯色降级）。"""
    if not _env_on("XCUR_GLASS", True):
        return None
    try:
        g = GlassBackground(window)
        g.install()
        return g
    except Exception:
        return None
