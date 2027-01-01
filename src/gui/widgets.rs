//! 活贝塞尔动画组件：进度条补间、弹窗淡入/位移、光标轨迹样条、
//! 环形指示、流式光带。全部由 egui 每帧绘制，无定时器“跳帧”动画。

use eframe::egui::{self, Color32, Pos2, Rect, Rounding, Stroke, Vec2};
use super::bezier::{self, BEZIER_BACK, BEZIER_EASE, BEZIER_OUT, Cubic, Follow, SplineTrack, Tween, Vec2 as BV};

const ACCENT: Color32 = Color32::from_rgb(0x3d, 0xae, 0xe9);
const ACCENT_HOVER: Color32 = Color32::from_rgb(0x2f, 0x9b, 0xd4);
const PANEL: Color32 = Color32::from_rgb(0x24, 0x25, 0x26);
const TRACK: Color32 = Color32::from_rgb(0x3a, 0x3c, 0x3e);

/// 8ms 节拍器（对齐 Python 版 QTimer 8ms PreciseTimer）
pub struct Ticker { last: std::time::Instant }
impl Ticker {
    pub fn new() -> Self { Self { last: std::time::Instant::now() } }
    pub fn dt(&mut self) -> f64 {
        let now = std::time::Instant::now();
        let d = (now - self.last).as_secs_f64();
        self.last = now;
        d.clamp(0.0, 0.05)
    }
}

/// 活贝塞尔进度条：高度 8、不显文字；目标值只改不重启；带流动光带 + 回弹尾迹
pub struct LiveBar { pub val: Tween, pub glow: f64, pub trail: f64, prev: f64 }
impl LiveBar {
    pub fn new() -> Self {
        let mut v = Tween::new(0.0);
        v.set_curve(BEZIER_EASE);
        v.set_duration(bezier::TWEEN_SECONDS);
        Self { val: v, glow: 0.0, trail: 0.0, prev: 0.0 }
    }
    pub fn set(&mut self, pct: f64) { self.val.set_target(pct.clamp(0.0, 100.0)); }
    pub fn jump(&mut self, pct: f64) { self.val.jump(pct.clamp(0.0, 100.0)); self.prev = self.val.value; }
    pub fn tick(&mut self, dt: f64) {
        let before = self.val.value;
        self.val.advance(dt);
        let v = self.val.value;
        if (v - self.prev).abs() > 0.05 { self.glow = 1.0; }
        self.prev = v;
        let delta = v - before;
        // 尾迹：前进时轻微过冲（回弹曲线），回落后回稳
        self.trail = bezier::spring_out((self.trail + delta / 12.0).clamp(0.0, 1.0)) * 0.5 + self.trail * 0.5;
        self.glow *= (1.0 - dt * 3.0).max(0.0);
        self.trail *= (1.0 - dt * 2.2).max(0.0);
    }
    pub fn paint(&self, ui: &mut egui::Ui, rect: Rect, time: f64) {
        let p = ui.painter();
        p.rect_filled(rect, Rounding::same(4.0), TRACK);
        let w = (rect.width() * (self.val.value / 100.0).clamp(0.0, 1.0) as f32).max(if self.val.value > 0.0 { 6.0 } else { 0.0 });
        if w > 0.0 {
            let mut fill = Rect::from_min_size(rect.min, Vec2::new(w, rect.height()));
            let mut r = Rounding::same(4.0);
            if fill.right() > rect.right() { fill = Rect::from_min_max(fill.min, rect.max); }
            if fill.width() < 8.0 { r = Rounding::same(fill.width() / 2.0); }
            p.rect_filled(fill, r, ACCENT);
            // 流动光带（活的）
            let band = (time * 0.9).rem_euclid(1.0) as f32;
            let cx = fill.min.x + band * fill.width().max(1.0);
            let hl = Rect::from_center_size(Pos2::new(cx, fill.center().y), Vec2::new(38.0, fill.height()));
            let g = (self.glow * 90.0 + 40.0) as u8;
            p.rect_filled(hl.intersect(fill), Rounding::same(4.0), Color32::from_rgba_unmultiplied(255, 255, 255, g));
            // 端点呼吸
            let pr = 3.0 + (time * 6.0).sin() as f32 * 1.2 + self.glow as f32 * 2.0;
            p.circle_filled(Pos2::new(fill.right() - 1.0, fill.center().y), pr, ACCENT_HOVER);
        }
    }
}

/// 模态进度弹窗：淡入 220ms(EASE_OUT) + 位移 300ms(EASE_BACK, 下移14px→0)，
/// 关闭时反向淡出；标题、百分比、大小、文件名（中段省略）、取消按钮
pub struct DialogAnim {
    pub bar: LiveBar,
    pub shown_pct: f64,
    alpha: f64,
    move_t: f64,
    opening: bool,
    visible: bool,
    pub track: SplineTrack,
    pub cursor_follow: Follow,
    orbit: f64,
}

impl DialogAnim {
    pub fn new() -> Self {
        Self { bar: LiveBar::new(), shown_pct: 0.0, alpha: 0.0, move_t: 0.0, opening: true, visible: false,
               track: SplineTrack::new(), cursor_follow: Follow::new(BV::new(0.0, 0.0)), orbit: 0.0 }
    }
    pub fn open(&mut self, ctx: &egui::Context) {
        self.visible = true; self.opening = true; self.alpha = 0.0; self.move_t = 0.0; self.shown_pct = 0.0;
        self.bar.jump(0.0);
        ctx.request_repaint();
    }
    pub fn close(&mut self) { self.opening = false; }
    pub fn tick_pct(&mut self, ctx: &egui::Context, pct: f64) {
        let target = if pct >= 100.0 { 100.0 } else { pct };
        self.bar.set(target);
        if self.shown_pct != target { ctx.request_repaint(); }
    }
    pub fn show(&mut self, ctx: &egui::Context, active: bool, title: &str, pct: f64, size: &str, file: &str, cursor: &mut BV) -> bool {
        let mut cancelled = false;
        if !active && !self.visible { return false; }
        if !active && self.visible { self.opening = false; }
        let dt_ctx = ctx.input(|i| i.unstable_dt.min(0.05) as f64);
        // 动画推进（220ms 淡入 / 300ms 位移）
        let da = if self.opening { 0.22 } else { 0.18 };
        let dm = if self.opening { 0.30 } else { 0.22 };
        let old_a = self.alpha;
        self.alpha += ((if self.opening { 1.0 } else { 0.0 }) - self.alpha) * (dt_ctx / da).clamp(0.0, 1.0);
        self.move_t = (self.move_t + (if self.opening { dt_ctx / dm } else { -dt_ctx / dm })).clamp(0.0, 1.0);
        self.orbit = (self.orbit + dt_ctx * 1.4).rem_euclid(1.0);
        self.bar.tick(dt_ctx);
        self.shown_pct = self.bar.val.value;
        // 光标轨迹（活的样条）
        if cursor.x > 0.0 || cursor.y > 0.0 {
            self.cursor_follow.set(120.0, 18.0);
            let p = self.cursor_follow.advance(*cursor, dt_ctx);
            if self.track.is_empty() || BV::new(p.x, p.y).dist(self.track.pts.last().copied().unwrap_or(BV::new(p.x, p.y))).len() > 6.0 {
                self.track.push(BV::new(p.x, p.y));
                if self.track.len() > 24 { let n = self.track.len() - 24; self.track.pts.drain(0..n); }
            }
        }
        if (self.alpha - old_a).abs() > 0.001 { ctx.request_repaint(); }
        if !self.opening && self.alpha < 0.02 { self.visible = false; return false; }

        let layer = egui::LayerId::new(egui::Order::Foreground, egui::Id::new("xcurMask"));
        let scr = ctx.screen_rect();
        let painter = ctx.layer_painter(layer);
        // 遮罩 rgba(0,0,0,0.35) × alpha
        painter.rect_filled(scr, 0.0, Color32::from_rgba_premultiplied(0, 0, 0, (0.35 * self.alpha * 255.0) as u8));
        // 轨迹（光标贝塞尔拖尾）
        if self.track.len() >= 2 {
            let mut pts: Vec<Pos2> = Vec::new();
            for i in 0..self.track.len() - 1 { if let Some(s) = self.track.segment(i) { for k in 0..=6 { let q = s.at(k as f64 / 6.0); pts.push(Pos2::new(q.x as f32, q.y as f32)); } } }
            if pts.len() >= 2 {
                painter.add(egui::Shape::line(pts.clone(), Stroke::new(1.5, Color32::from_rgba_unmultiplied(0x3d, 0xae, 0xe9, (90.0 * self.alpha) as u8))));
            }
        }
        let a = self.alpha;
        let dy = ((bezier::ease(&BEZIER_BACK, self.move_t as f64) - 1.0) * 14.0 + 14.0 * (1.0 - self.move_t as f64)) as f32;
        let size_pt = Vec2::new(420.0, 190.0);
        let center = Pos2::new(scr.center().x, scr.center().y + dy);
        let dlg = Rect::from_center_size(center, size_pt);
        painter.rect_filled(dlg, Rounding::same(14.0), Color32::from_rgba_premultiplied(PANEL.r(), PANEL.g(), PANEL.b(), (245.0 * a) as u8));
        painter.rect_stroke(dlg, Rounding::same(14.0), Stroke::new(1.0, Color32::from_rgba_unmultiplied(255, 255, 255, (26.0 * a) as u8)));
        // 顶部环指示
        let ring_c = Pos2::new(dlg.left() + 30.0, dlg.top() + 28.0);
        painter.circle_stroke(ring_c, 9.0, Stroke::new(2.5, Color32::from_rgba_unmultiplied(0x3a, 0x3c, 0x3e, (255.0 * a) as u8)));
        let sweep = (self.orbit * std::f64::consts::TAU) as f32;
        let mut pts = Vec::new();
        for k in 0..=24 { let t = k as f32 / 24.0; let ang = sweep * t; let rr = 9.0; pts.push(Pos2::new(ring_c.x + ang.sin() * rr, ring_c.y - ang.cos() * rr)); }
        painter.add(egui::Shape::line(pts, Stroke::new(2.5, Color32::from_rgba_unmultiplied(0x3d, 0xae, 0xe9, (230.0 * a * (if pct < 100.0 { 1.0 } else { 0.0 })) as u8))));

        // 内容区（子 Ui）
        let mut ui = egui::Ui::new(ctx.clone(), egui::LayerId::new(egui::Order::Foreground, egui::Id::new("xcurProgressDialogLayer")), egui::UiBuilder::new().id_salt("xcurProgressDialog").max_rect(dlg.shrink2(Vec2::new(24.0, 20.0))));
        ui.set_opacity(a as f32);
        ui.vertical(|ui| {
            ui.horizontal(|ui| {
                ui.add_space(26.0);
                ui.label(egui::RichText::new(title).size(14.5).strong().color(Color32::from_gray(230)));
                ui.add_space(ui.available_width() - 60.0);
                ui.label(egui::RichText::new(format!("{}%", pct.round() as i64)).size(13.0).color(ACCENT));
            });
            ui.add_space(8.0);
            let r = ui.allocate_exact_size(Vec2::new(ui.available_width(), 8.0), egui::Sense::hover()).0;
            self.bar.paint(ui, r, ctx.input(|i| i.time));
            ui.add_space(10.0);
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new(size).size(11.5).color(Color32::from_gray(150)));
                ui.add_space(ui.available_width() - 80.0);
                if ui.add(egui::Button::new("取消").small()).clicked() { cancelled = true; }
            });
            ui.add_space(4.0);
            ui.label(egui::RichText::new(ellipsize_w(file, 34)).size(11.0).color(Color32::from_gray(130)));
        });
        if a < 1.0 || active { ctx.request_repaint_after(std::time::Duration::from_millis(8)); }
        cancelled
    }
}

/// 中段省略（CJK 算 2 列，对齐 _ellipsize_w）
pub fn ellipsize_w(s: &str, max_cols: usize) -> String {
    let cols: Vec<(char, usize)> = s.chars().map(|c| (c, if c as u32 > 0x1100 && wide(c) { 2 } else { 1 })).collect();
    let total: usize = cols.iter().map(|c| c.1).sum();
    if total <= max_cols { return s.to_string(); }
    if max_cols <= 2 { return "..".into(); }
    let half = (max_cols - 2) / 2;
    let mut l = String::new(); let mut lc = 0;
    for (c, w) in &cols { if lc + w > half { break; } l.push(*c); lc += w; }
    let mut r = String::new(); let mut rc = 0;
    for (c, w) in cols.iter().rev() { if rc + w > max_cols - 2 - half { break; } r.insert(0, *c); rc += w; }
    format!("{}…{}", l.trim_end(), r.trim_start())
}

fn wide(c: char) -> bool {
    matches!(c as u32,
        0x1100..=0x115F | 0x2E80..=0x303E | 0x3041..=0x3094 | 0x30A1..=0x30FA |
        0x3105..=0x312C | 0x3131..=0x318E | 0x3190..=0x31BF | 0x3200..=0x321E |
        0x3220..=0x3247 | 0x3250..=0x4DBF | 0x4E00..=0x9FFF | 0xA000..=0xA48C |
        0xAC00..=0xD7A3 | 0xF900..=0xFA6D | 0xFA70..=0xFAD9 | 0xFE10..=0xFE19 |
        0xFE30..=0xFE52 | 0xFE54..=0xFE66 | 0xFE68..=0xFE6B | 0xFF01..=0xFF60 | 0xFFE0..=0xFFE6)
}

#[allow(dead_code)]
fn _cubic_demo(p0: BV, p1: BV, p2: BV, p3: BV, t: f64) -> BV {
    Cubic { p0, p1, p2, p3 }.at(t)
}

#[allow(dead_code)]
fn _align() { let _ = (BEZIER_BACK, BEZIER_EASE, Follow::new(BV::new(0.0, 0.0)), Tween::new(0.0)); }
