"""GUI 动画：贝塞尔缓动 + 带补间的进度条。

进度条不瞬跳：setValue 只是设定"目标值"，显示值在 duration 毫秒内
按三次贝塞尔曲线滑过去。默认 cubic-bezier(0.42, 0, 0.58, 1)（ease-in-out）。
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Property
from PySide6.QtWidgets import QProgressBar


def make_bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    """用控制点造一条三次贝塞尔缓动曲线（等价于 CSS cubic-bezier）。"""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(__import__("sys").modules["PySide6"].QtCore.QPointF(x1, y1),
                            __import__("sys").modules["PySide6"].QtCore.QPointF(x2, y2),
                            __import__("sys").modules["PySide6"].QtCore.QPointF(1.0, 1.0))
    return c


# ease-in-out：两头慢、中间快
BEZIER_EASE = (0.42, 0.0, 0.58, 1.0)
# ease-out：起步快、收尾慢（弹窗淡入用）
BEZIER_OUT = (0.16, 1.0, 0.3, 1.0)
# 轻微回过冲（弹窗位移用，峰值略过 1）
BEZIER_BACK = (0.34, 1.06, 0.64, 1.0)

EASE = make_bezier(*BEZIER_EASE)
EASE_OUT = make_bezier(*BEZIER_OUT)
EASE_BACK = make_bezier(*BEZIER_BACK)


class AnimatedProgressBar(QProgressBar):
    """带贝塞尔补间的进度条。

    对外当普通 QProgressBar 用（setRange/setValue），
    但 setValue 不瞬跳，而是在 duration 毫秒内用贝塞尔缓动滑到目标值。
    """

    def __init__(self, parent=None, duration: int = 320, easing=EASE):
        super().__init__(parent)
        self._disp = 0.0
        self._duration = duration
        self._easing = easing
        self._anim = QPropertyAnimation(self, b"dispValue", self)
        self._anim.setEasingCurve(easing)
        super().setValue(0)

    def _get_disp(self) -> float:
        return self._disp

    def _set_disp(self, v: float) -> None:
        self._disp = float(v)
        super().setValue(int(round(self._disp)))

    dispValue = Property(float, _get_disp, _set_disp)

    def setValue(self, v: int) -> None:  # noqa: N802 (Qt 命名)
        """设目标值，不瞬跳；在 duration 内用贝塞尔补间过去。"""
        target = max(self.minimum(), min(self.maximum(), int(v)))
        cur_target = int(round(self._anim.endValue())) if self._anim.state() == QPropertyAnimation.Running else int(round(self._disp))
        if target == cur_target:
            return
        span = abs(target - cur_target)
        # 小跳动短、大跳动长一点，但都控制在 ~0.2~0.5s
        dur = max(140, int(self._duration * min(1.0, span / 40 + 0.35)))
        self._anim.stop()
        self._anim.setStartValue(float(self._disp))
        self._anim.setEndValue(float(target))
        self._anim.setDuration(dur)
        self._anim.start()

    def value_now(self) -> float:
        """当前显示值（动画进行中的实时值）。"""
        return self._disp

    def finish_immediate(self) -> None:
        """定格到最大值，不拖尾。"""
        self._anim.stop()
        self._disp = float(self.maximum())
        super().setValue(self.maximum())
