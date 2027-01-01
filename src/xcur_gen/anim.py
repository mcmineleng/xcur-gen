"""GUI 动画：vsync 自驱动的贝塞尔补间进度条。

设计要点（为什么不用 QPropertyAnimation）：
  * QPropertyAnimation 由 QUnifiedTimer 驱动，间隔写死 ~16ms，高刷屏锁 60FPS；
  * 打包线程高频发进度，若每次 setValue 都重启动画，动画永远停在起步段，
    看起来又卡又不像贝塞尔。
本模块改为：
  * 只维护 _target（目标值）与 _disp（显示值）；paintEvent 每次由 vsync 触发时
    按真实经过时间把 _disp 朝 _target 用贝塞尔缓动推进 → 帧率跟屏幕、不被信号淹。
  * 新目标到来不重启任何东西，只改终点，动画自然平滑衔接。
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEasingCurve, QPointF, QTimer, Qt, Signal
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QProgressBar


def make_bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    """用控制点造一条三次贝塞尔缓动曲线（等价 CSS cubic-bezier）。"""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return c


# ease-in-out：两头慢、中间快（进度条主曲线）
BEZIER_EASE = (0.42, 0.0, 0.58, 1.0)
# ease-out：起步快、收尾慢（弹窗淡入）
BEZIER_OUT = (0.16, 1.0, 0.3, 1.0)
# 轻微回过冲（弹窗位移，峰值略过 1）
BEZIER_BACK = (0.34, 1.06, 0.64, 1.0)

EASE = make_bezier(*BEZIER_EASE)
EASE_OUT = make_bezier(*BEZIER_OUT)
EASE_BACK = make_bezier(*BEZIER_BACK)

# 显示值推进：整个跨度用这么长时间走完（秒）。目标中途更新会重算，不会重启。
_TWEEN_SECONDS = 0.42
# 每帧显示值至少前进的比例下限，避免极慢尾巴看起来“粘住”
_MIN_EPS = 0.004


class AnimatedProgressBar(QProgressBar):
    """vsync 自驱动、贝塞尔缓动、不瞬跳也不重启的进度条。

    对外当普通 QProgressBar 用（setRange / setValue）。
    setValue 只改“目标值”，显示值在每个 paintEvent（与屏幕垂直同步对齐）
    按真实经过时间朝目标推进 → 高刷屏更顺、且不被高频进度信号打断。
    """

    pctTick = Signal(int)  # 显示值每推进一帧就发一次（供百分比标签同帧刷新）

    def __init__(self, parent=None, duration: int = 420, easing=EASE):
        super().__init__(parent)
        self.setTextVisible(False)
        self._disp = 0.0          # 当前显示值（浮点）
        self._target = 0.0        # 目标值
        self._from = 0.0          # 本次补间起点
        self._t0 = 0.0            # 本次补间起始单调时刻
        self._span_dur = max(0.12, (duration or 420) / 1000.0)
        self._easing = easing
        self._finished = False
        self._frames = 0          # 累计推进帧数（诊断用）
        self._last_emit_v = None
        # 兜底心跳：进度不动时（没 paint）也保证补间能走完并停稳
        self._tick = QTimer(self)
        self._tick.setTimerType(Qt.PreciseTimer)
        self._tick.setInterval(8)
        self._tick.timeout.connect(self._advance)
        super().setValue(0)

    # ---- 对外 API（兼容 QProgressBar）----
    def setValue(self, v: int) -> None:  # noqa: N802
        target = float(max(self.minimum(), min(self.maximum(), int(v))))
        if target == self._target:
            return
        # 以“当前显示值”为起点重新朝新目标补间（不重启定时器、不打断渲染）
        self._from = self._disp
        self._target = target
        self._t0 = time.monotonic()
        self._finished = False
        # 跨度越大给的时间越长一点，但设上限，避免大跳拖沓
        span = abs(target - self._from)
        self._span_dur = max(0.14, min(0.6, _TWEEN_SECONDS * (0.5 + span / 60.0)))
        if not self._tick.isActive():
            self._tick.start()
        self.update()

    def value_now(self) -> float:
        """当前显示值（动画进行中的实时值）。"""
        return self._disp

    def finish_immediate(self) -> None:
        """定格到最大值，不拖尾。"""
        self._tick.stop()
        self._disp = float(self.maximum())
        self._target = float(self.maximum())
        self._finished = True
        super().setValue(self.maximum())
        self.update()

    # ---- 内部：推进 ----
    def _advance(self) -> None:
        if self._finished:
            self._tick.stop()
            return
        now = time.monotonic()
        t = (now - self._t0) / self._span_dur if self._span_dur > 0 else 1.0
        if t >= 1.0:
            self._disp = self._target
            self._finished = True
            self._tick.stop()
        else:
            e = self._easing.valueForProgress(max(0.0, min(1.0, t)))
            self._disp = self._from + (self._target - self._from) * e
        v = int(round(self._disp))
        self._frames += 1
        super().setValue(v)
        if v != self._last_emit_v:
            self._last_emit_v = v
            self.pctTick.emit(v)

    def paintEvent(self, ev: QPaintEvent) -> None:  # noqa: N802
        # 每次重绘（含 vsync 触发）先推进一帧，再交给原生绘制 → 帧率跟屏幕
        if not self._finished:
            self._advance()
        super().paintEvent(ev)


__all__ = ["AnimatedProgressBar", "make_bezier", "EASE", "EASE_OUT",
           "EASE_BACK", "BEZIER_EASE", "BEZIER_OUT", "BEZIER_BACK"]
