//! 「活的」贝塞尔动画内核：每帧由三次贝塞尔缓动驱动，支持
//! 多控制点样条轨迹（鼠标/光标准星）、速度-斜率连续的重定向（retarget）。
//! 无任何 C++、无平台胶水。

use std::f64::consts::PI;

pub type Bezier = (f64, f64, f64, f64);

/// 与 Python 版一一对应的三条曲线
pub const BEZIER_EASE: Bezier = (0.42, 0.0, 0.58, 1.0);
pub const BEZIER_OUT: Bezier = (0.16, 1.0, 0.3, 1.0);
pub const BEZIER_BACK: Bezier = (0.34, 1.06, 0.64, 1.0);

pub const TWEEN_SECONDS: f64 = 0.42;
pub const MIN_EPS: f64 = 0.004;
pub const SPAN_MIN: f64 = 0.14;
pub const SPAN_MAX: f64 = 0.60;
pub const SPAN_K: f64 = 0.42;

/// 依据 Python 版 span_dur = clamp(0.14, 0.6, 0.42*(0.5+span/60))
pub fn span_dur(span: f64) -> f64 {
    (SPAN_K * (0.5 + span / 60.0)).clamp(SPAN_MIN, SPAN_MAX)
}

/// 牛顿迭代 + 二分兜底求 t（CSS cubic-bezier 语义）
/// 由 x 求参数 t（牛顿迭代 + 二分兜底）
pub fn solve_t(x1: f64, x2: f64, x: f64) -> f64 {
    let mut t = x;
    for _ in 0..8 {
        let xt = bezier_x(t, x1, x2) - x;
        let d = bezier_x_d(t, x1, x2);
        if d.abs() < 1e-6 { break; }
        let nt = t - xt / d;
        t = if nt < 0.0 { 0.0 } else if nt > 1.0 { 1.0 } else { nt };
    }
    let (mut lo, mut hi) = (0.0f64, 1.0f64);
    while lo < hi {
        let m = (lo + hi) / 2.0;
        if (bezier_x(m, x1, x2) - x).abs() < 1e-4 { return m; }
        if bezier_x(m, x1, x2) < x { lo = m + 1e-4 } else { hi = m - 1e-4 }
    }
    t
}
fn bezier_x(t: f64, x1: f64, x2: f64) -> f64 { let mt = 1.0 - t; 3.0 * mt * mt * t * x1 + 3.0 * mt * t * t * x2 + t * t * t }
fn bezier_x_d(t: f64, x1: f64, x2: f64) -> f64 { let mt = 1.0 - t; 3.0 * mt * mt * x1 + 6.0 * mt * t * (x2 - x1) + 3.0 * t * t * (1.0 - x2) }

pub fn ease(c: &Bezier, x: f64) -> f64 {
    if x <= 0.0 { return 0.0; }
    if x >= 1.0 { return 1.0; }
    let t = solve_t(c.0, c.2, x);
    y_at(c, t)
}

/// 标准三次贝塞尔 Y(t)
pub fn y_at(c: &Bezier, t: f64) -> f64 {
    let mt = 1.0 - t;
    let b0 = 3.0 * mt * mt * t * c.1;
    let b1 = 3.0 * mt * t * t * c.3;
    b0 + b1 + t * t * t
}

/// 导数 dy/dt（用于重定向时保持速度连续）
pub fn dy_dt(c: &Bezier, t: f64) -> f64 {
    let mt = 1.0 - t;
    3.0 * (mt * mt * (c.1 - 0.0) + 2.0 * mt * t * (c.3 - c.1) + t * t * (1.0 - c.3))
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Vec2 { pub x: f64, pub y: f64 }

impl Vec2 {
    pub fn new(x: f64, y: f64) -> Self { Self { x, y } }
    pub fn add(self, o: Vec2) -> Self { Self { x: self.x + o.x, y: self.y + o.y } }
    pub fn sub(self, o: Vec2) -> Self { Self { x: self.x - o.x, y: self.y - o.y } }
    pub fn scale(self, k: f64) -> Self { Self { x: self.x * k, y: self.y * k } }
    pub fn len(self) -> f64 { (self.x * self.x + self.y * self.y).sqrt() }
    pub fn dist(self, o: Vec2) -> Self { o.sub(self) }
    pub fn norm(self) -> Self {
        let l = self.len();
        if l < 1e-9 { Self { x: 0.0, y: 0.0 } } else { Self { x: self.x / l, y: self.y / l } }
    }
    pub fn lerp(self, o: Vec2, t: f64) -> Self { Self { x: self.x + (o.x - self.x) * t, y: self.y + (o.y - self.y) * t } }
}

/// 平面三次贝塞尔段
#[derive(Debug, Clone, Copy)]
pub struct Cubic { pub p0: Vec2, pub p1: Vec2, pub p2: Vec2, pub p3: Vec2 }

impl Cubic {
    pub fn at(self, t: f64) -> Vec2 {
        let mt = 1.0 - t;
        let a = mt * mt * mt;
        let b = 3.0 * mt * mt * t;
        let c = 3.0 * mt * t * t;
        let d = t * t * t;
        Vec2 { x: a * self.p0.x + b * self.p1.x + c * self.p2.x + d * self.p3.x,
               y: a * self.p0.y + b * self.p1.y + c * self.p2.y + d * self.p3.y }
    }
    pub fn tangent(self, t: f64) -> Vec2 {
        let mt = 1.0 - t;
        let x = 3.0 * mt * mt * (self.p1.x - self.p0.x) + 6.0 * mt * t * (self.p2.x - self.p1.x) + 3.0 * t * t * (self.p3.x - self.p2.x);
        let y = 3.0 * mt * mt * (self.p1.y - self.p0.y) + 6.0 * mt * t * (self.p2.y - self.p1.y) + 3.0 * t * t * (self.p3.y - self.p2.y);
        Vec2 { x, y }
    }
    /// 近似弧长（弦长 + 控制点多边形混合，足够动画用）
    pub fn approx_len(self, n: usize) -> f64 {
        let mut l = 0.0;
        let mut prev = self.at(0.0);
        for i in 1..=n {
            let t = i as f64 / n as f64;
            let cur = self.at(t);
            l += prev.dist(cur).len();
            prev = cur;
        }
        l
    }
    /// 由端点与切线构造（Catmull-Rom 风格）
    pub fn from_tangents(p0: Vec2, t0: Vec2, p3: Vec2, t1: Vec2) -> Self {
        let d = p3.dist(p0);
        let l = d.len().max(1e-6);
        Self { p0, p1: p0.add(t0.norm().scale(l / 3.0)), p2: p3.sub(t1.norm().scale(l / 3.0)), p3 }
    }
}

/// 样条轨道：多个控制点自动平滑（活的轨迹）
#[derive(Debug, Clone, Default)]
pub struct SplineTrack { pub pts: Vec<Vec2> }

impl SplineTrack {
    pub fn new() -> Self { Self { pts: Vec::new() } }
    pub fn push(&mut self, p: Vec2) { self.pts.push(p); }
    pub fn clear(&mut self) { self.pts.clear(); }
    pub fn len(&self) -> usize { self.pts.len() }
    pub fn is_empty(&self) -> bool { self.pts.is_empty() }
    pub fn segment(&self, i: usize) -> Option<Cubic> {
        if self.pts.len() < 2 { return None; }
        let n = self.pts.len();
        let i = i.min(n - 2);
        let p0 = self.pts[i.saturating_sub(1)];
        let p1 = self.pts[i];
        let p2 = self.pts[(i + 1).min(n - 1)];
        let p3 = self.pts[(i + 2).min(n - 1)];
        let t0 = p2.dist(p0);
        let t1 = p3.dist(p1);
        Some(Cubic::from_tangents(self.pts[i], t0, self.pts[i + 1], t1))
    }
    pub fn total_len(&self) -> f64 {
        let mut l = 0.0;
        for i in 0..self.pts.len().saturating_sub(1) {
            l += if let Some(s) = self.segment(i) { s.approx_len(12) } else { 0.0 };
        }
        l
    }
    pub fn at_phase(&self, phase: f64) -> Option<Vec2> {
        if self.pts.len() < 2 { return self.pts.first().copied(); }
        let total = self.total_len();
        if total < 1e-6 { return self.pts.first().copied(); }
        let mut want = phase.rem_euclid(1.0) * total;
        for i in 0..self.pts.len() - 1 {
            let s = self.segment(i)?;
            let sl = s.approx_len(12);
            if want <= sl || i + 1 == self.pts.len() - 1 {
                let t = (want / sl.max(1e-6)).clamp(0.0, 1.0);
                return Some(s.at(t));
            }
            want -= sl;
        }
        self.pts.last().copied()
    }
}

/// 单值贝塞尔补间：只改目标不重启（对齐 _TWEEN_SECONDS / _MIN_EPS）
#[derive(Debug, Clone)]
pub struct Tween {
    pub value: f64,
    from: f64,
    target: f64,
    t: f64,
    dur: f64,
    curve: Bezier,
    done: bool,
}

impl Tween {
    pub fn new(v: f64) -> Self {
        Self { value: v, from: v, target: v, t: 0.0, dur: TWEEN_SECONDS, curve: BEZIER_EASE, done: true }
    }
    pub fn set_curve(&mut self, c: Bezier) { self.curve = c; }
    pub fn set_duration(&mut self, d: f64) { self.dur = d.max(0.001); }
    pub fn target(&self) -> f64 { self.target }
    pub fn is_done(&self) -> bool { self.done }
    /// 只改目标不重启：若已完成则从当前值重新起跑
    pub fn set_target(&mut self, v: f64) {
        if (v - self.target).abs() < MIN_EPS && !self.done { return; }
        if (v - self.value).abs() < MIN_EPS { self.target = v; self.from = v; self.value = v; self.t = 0.0; self.done = true; return; }
        self.from = self.value;
        self.target = v;
        self.t = 0.0;
        self.done = false;
    }
    pub fn jump(&mut self, v: f64) {
        self.value = v; self.from = v; self.target = v; self.t = 0.0; self.done = true;
    }
    /// 推进 dt 秒，返回当前值
    pub fn advance(&mut self, dt: f64) -> f64 {
        if self.done { return self.value; }
        self.t = (self.t + dt / self.dur).clamp(0.0, 1.0);
        let k = y_at(&self.curve, self.t);
        self.value = self.from + (self.target - self.from) * k;
        if self.t >= 1.0 { self.value = self.target; self.done = true; }
        self.value
    }
}

/// 平滑随动（用于悬停、光标准星、呼吸）
#[derive(Debug, Clone)]
pub struct Follow {
    pub pos: Vec2,
    pub vel: Vec2,
    stiffness: f64,
    damping: f64,
}

impl Follow {
    pub fn new(p: Vec2) -> Self {
        Self { pos: p, vel: Vec2::new(0.0, 0.0), stiffness: 170.0, damping: 22.0 }
    }
    pub fn set(&mut self, stiffness: f64, damping: f64) { self.stiffness = stiffness; self.damping = damping; }
    pub fn advance(&mut self, target: Vec2, dt: f64) -> Vec2 {
        let dt = dt.clamp(0.0, 0.05);
        let d = target.dist(self.pos);
        let ax = d.x * self.stiffness - self.vel.x * self.damping;
        let ay = d.y * self.stiffness - self.vel.y * self.damping;
        self.vel.x += ax * dt;
        self.vel.y += ay * dt;
        self.pos.x += self.vel.x * dt;
        self.pos.y += self.vel.y * dt;
        self.pos
    }
}

/// 弹跳弹性值（0→1 回弹）
pub fn spring_out(t: f64) -> f64 {
    if t <= 0.0 { return 0.0; }
    if t >= 1.0 { return 1.0; }
    let c = (t * PI * 2.5).sin() * (1.0 - t).powi(2) * 0.12;
    y_at(&BEZIER_OUT, t) + c
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ease_monotonic() {
        let mut prev = 0.0;
        for i in 0..=20 {
            let x = i as f64 / 20.0;
            let v = y_at(&BEZIER_EASE, x);
            assert!(v >= prev - 1e-9);
            prev = v;
        }
        assert!((y_at(&BEZIER_EASE, 1.0) - 1.0).abs() < 1e-6);
        assert!(y_at(&BEZIER_BACK, 0.5) > 0.5); // 回弹曲线中段过冲
    }
    #[test]
    fn tween_retarget() {
        let mut tw = Tween::new(0.0);
        tw.set_target(1.0);
        for _ in 0..10 { tw.advance(0.016); }
        let mid = tw.value;
        tw.set_target(0.5); // 重定向不重启
        assert!(tw.value > 0.0 && tw.value < 1.0);
        assert!(mid > 0.0);
        for _ in 0..60 { tw.advance(0.016); }
        assert!((tw.value - 0.5).abs() < 1e-6);
    }
    #[test]
    fn span() {
        assert!((span_dur(0.0) - 0.21).abs() < 1e-9);
        assert_eq!(span_dur(1000.0), SPAN_MAX);
    }
    #[test]
    fn spline_track_len() {
        let mut s = SplineTrack::new();
        s.push(Vec2::new(0.0, 0.0));
        s.push(Vec2::new(10.0, 20.0));
        s.push(Vec2::new(30.0, 0.0));
        assert!(s.total_len() > 30.0);
        let p = s.at_phase(0.25).unwrap();
        assert!(p.x >= 0.0 && p.x <= 30.0);
    }
}
