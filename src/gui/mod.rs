use egui::Pos2;
//! egui/eframe 图形界面：复刻 Python(qfluentwidgets) 版三栏布局
//! （打包 / 生成脚本 / 安装 + 底部状态栏 + 模态进度弹窗），
//! 并把「死动画」升级为每帧驱动的活贝塞尔动画（bezier 模块）。

pub mod bezier;
#[allow(dead_code)]
mod widgets;

use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use eframe::egui::{self, Color32, RichText, Stroke, Vec2 as EgVec2};

use crate::errors;
use crate::progress::{self, ProgressSink};

const NAV_W: f32 = 210.0;
const BOTTOM_H: f32 = 34.0;
const TITLE: &str = "xcur-gen";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Page { Package, Generate, Install }

#[derive(Debug, Clone, PartialEq)]
enum MsgKind { Log, Ok, Warn, Err }

#[derive(Debug, Clone)]
struct Msg { kind: MsgKind, text: String }

#[derive(Debug, Default, Clone)]
struct Prog {
    active: bool,
    title: String,
    pct: f32,
    pct_shown: i64,
    size: String,
    file: String,
    done_bytes: u64,
    total_bytes: u64,
}

#[derive(Debug)]
struct Shared {
    msgs: Vec<Msg>,
    prog: Prog,
    running: bool,
}

impl Shared {
    fn push_log(&mut self, s: String) {
        let k = if s.contains("失败") || s.contains("错误") || s.contains("不支持") { MsgKind::Err }
                else if s.contains("警告") || s.contains("WARN") { MsgKind::Warn }
                else { MsgKind::Ok };
        self.msgs.push(Msg { kind: k, text: s });
        if self.msgs.len() > 500 { let n = self.msgs.len() - 500; self.msgs.drain(0..n); }
    }
}

struct GuiSink { sh: Arc<Mutex<Shared>> }
impl ProgressSink for GuiSink {
    fn set_total(&self, t: u64) { if let Ok(mut s) = self.sh.lock() { s.prog.total_bytes = t; s.prog.active = true; } }
    fn discovered(&self, _: &str, _: u64) {}
    fn completed(&self, name: &str, sz: u64) {
        if let Ok(mut s) = self.sh.lock() {
            let p = &mut s.prog;
            p.done_bytes += sz;
            p.file = name.to_string();
            if p.total_bytes > 0 { p.pct = (p.done_bytes as f64 / p.total_bytes as f64 * 100.0) as f32; }
        }
    }
    fn touch(&self, _: &str) {}
    fn finish(&self) { if let Ok(mut s) = self.sh.lock() { s.prog.pct = 100.0; } }
}

#[derive(Debug, Clone)]
struct JobSpec { page: Page, argv: Vec<String>, ok_msg: String }

struct App {
    sh: Arc<Mutex<Shared>>,
    page: Page,
    // 打包
    p_src: String, p_out: String, p_dir: String, p_fmt: usize, p_level: i32, p_comp: bool,
    // 生成
    g_src: String, g_out: String, g_layout: usize, g_fmt: usize, g_comp: bool, g_sys: String,
    // 安装
    i_src: String, i_layout: usize, i_mode: usize, i_custom: String, i_force: bool,
    //
    status: String,
    busy: bool,
    dlg: widgets::DialogAnim,
    nav_hover: bezier::Follow,
    t0: Instant,
    last: Instant,
    cursor: bezier::Vec2,
    nav_h: [f32; 3],
}

fn pick_file(save: bool, dir: bool) -> Option<PathBuf> {
    let d = rfd::FileDialog::new();
    if dir { if save { d.pick_folder() } else { d.pick_folder() } } else if save { d.save_file() } else { d.pick_file() }
}

impl App {
    fn new(sh: Arc<Mutex<Shared>>) -> Self {
        let now = Instant::now();
        Self {
            sh, page: Page::Package,
            p_src: String::new(), p_out: String::new(), p_dir: ".".into(), p_fmt: 0, p_level: -1, p_comp: true,
            g_src: String::new(), g_out: String::new(), g_layout: 0, g_fmt: 0, g_comp: true,
            g_sys: crate::core::SYSTEM_ICONS_DIR.into(),
            i_src: String::new(), i_layout: 0, i_mode: 0, i_custom: String::new(), i_force: false,
            status: "就绪".into(), busy: false,
            dlg: widgets::DialogAnim::new(), nav_hover: bezier::Follow::new(bezier::Vec2::new(0.0, 0.0)),
            t0: now, last: now, cursor: bezier::Vec2::new(0.0, 0.0),
            nav_h: [0.0; 3],
        }
    }

    fn collect(&self) -> JobSpec {
        let fmts = ["tar.gz", "tar", "tar.xz", "tar.bz2", "zip"];
        match self.page {
            Page::Package => {
                let mut argv = vec!["xcur-gen".into(), "--package".into(), self.p_src.clone(),
                                    "--package-dir".into(), self.p_dir.clone()];
                if !self.p_out.is_empty() { argv.push("-o".into()); argv.push(self.p_out.clone()); }
                if !self.p_comp { argv.push("--no-comp".into()); }
                argv.push("--archive".into()); argv.push(fmts[self.p_fmt.min(4)].into());
                if self.p_level != -1 { argv.push("--level".into()); argv.push(self.p_level.to_string()); }
                JobSpec { page: Page::Package, argv, ok_msg: "打包完成".into() }
            }
            Page::Generate => {
                let mut argv = vec!["xcur-gen".into(), self.g_src.clone(), "-o".into(), self.g_out.clone(),
                                    "--layout".into(), if self.g_layout == 0 { "local" } else { "bare" }.into()];
                if !self.g_comp { argv.push("--no-comp".into()); }
                argv.push("--archive".into()); argv.push(fmts[self.g_fmt.min(4)].into());
                argv.push("--sys-dir".into()); argv.push(self.g_sys.clone());
                JobSpec { page: Page::Generate, argv, ok_msg: "脚本已生成".into() }
            }
            Page::Install => {
                let mut argv = vec!["xcur-gen".into(), "--install".into(), self.i_src.clone(),
                                    "--layout".into(), if self.i_layout == 0 { "local" } else { "bare" }.into()];
                match self.i_mode {
                    0 => {}
                    1 => { argv.push("--install-path".into()); argv.push(PathBuf::from(&std::env::var("HOME").unwrap_or_default()).join(".icons").to_string_lossy().into_owned()); }
                    2 => { argv.push("--system-install".into()); }
                    _ => { argv.push("--install-path".into()); argv.push(self.i_custom.clone()); }
                }
                if self.i_force { argv.push("--force-install".into()); }
                JobSpec { page: Page::Install, argv, ok_msg: "安装完成".into() }
            }
        }
    }

    fn start(&mut self, ctx: &egui::Context) {
        if self.busy { return; }
        let spec = self.collect();
        let sh = self.sh.clone();
        {
            let mut s = sh.lock().unwrap();
            s.prog = Prog::default();
            s.prog.active = true;
            s.prog.title = match spec.page { Page::Package => "正在打包", Page::Generate => "正在生成脚本", Page::Install => "正在安装" }.into();
            s.running = true;
        }
        self.busy = true;
        self.dlg.open(ctx);
        errors::set_interrupted(false);
        let sh2 = sh.clone();
        let ctx2 = ctx.clone();
        std::thread::spawn(move || {
            let rc = crate::cli::run(Some(spec.argv[1..].iter().map(|s| s.clone()).collect()));
            let mut s = sh2.lock().unwrap();
            s.running = false;
            s.prog.active = false;
            if rc == 0 {
                s.push_log(format!("✅ {}（退出码 0）", spec.ok_msg));
            } else {
                s.push_log(format!("❌ 失败，退出码 {rc}"));
            }
            s.msgs.push(Msg { kind: MsgKind::Log, text: format!("[gui-perf] 退出码={rc}") });
            ctx2.request_repaint();
        });
    }

    fn cancel(&self) {
        errors::set_interrupted(true);
        if let Ok(mut s) = self.sh.lock() { s.push_log("已请求取消…".into()); }
    }

    // ---- 绘制 ----
    fn nav_item(ui: &mut egui::Ui, icon: &str, label: &str, cur: bool, hover: &mut f32, dt: f32) -> bool {
        let (rect, resp) = ui.allocate_exact_size(EgVec2::new(NAV_W - 24.0, 38.0), egui::Sense::click());
        let hov = resp.hovered();
        let target = if hov { 1.0 } else { 0.0 };
        *hover += (target - *hover) * (dt as f32 / 0.18).clamp(0.0, 1.0);
        let bg = if cur { Color32::from_rgba_premultiplied(0x3d, 0xae, 0xe9, 70) }
                 else { Color32::from_black_alpha((28.0 + 36.0 * *hover) as u8) };
        ui.painter().rect_filled(rect, 8.0, bg);
        if cur { ui.painter().rect_stroke(rect.shrink(0.5), 8.0, Stroke::new(1.0, Color32::from_rgb(0x3d, 0xae, 0xe9))); }
        let mut x = rect.left() + 12.0;
        ui.painter().text(Pos2::new(x, rect.center().y), egui::Align2::LEFT_CENTER, icon, egui::FontId::proportional(17.0), Color32::WHITE);
        x += 26.0;
        ui.painter().text(Pos2::new(x, rect.center().y), egui::Align2::LEFT_CENTER, label, egui::FontId::proportional(14.0),
            if cur || hov { Color32::WHITE } else { Color32::from_gray(160) });
        resp.clicked()
    }

    fn path_row(ui: &mut egui::Ui, label: &str, val: &mut String, dir: bool) {
        ui.label(RichText::new(label).size(12.5).color(Color32::from_gray(150)));
        ui.horizontal(|ui| {
            ui.add(egui::TextEdit::singleline(val).desired_width(ui.available_width() - 76.0).margin(egui::vec2(8.0, 6.0)));
            if ui.button("浏览").clicked() {
                if let Some(p) = pick_file(false, dir) { *val = p.to_string_lossy().into_owned(); }
            }
        });
        ui.add_space(6.0);
    }
}

impl eframe::App for App {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        let now = Instant::now();
        let dt = (now - self.last).as_secs_f64().min(0.05);
        self.last = now;
        let sh = ctx.input(|i| { self.cursor = bezier::Vec2::new(i.pointer.latest_pos().map(|p| p.x).unwrap_or(0.0) as f64, i.pointer.latest_pos().map(|p| p.y).unwrap_or(0.0) as f64); i.time });
        let _ = sh;
        ctx.request_repaint_after(Duration::from_millis(8));

        // 底部状态栏
        egui::TopBottomPanel::bottom("xcurBottomBar").exact_height(BOTTOM_H).show(ctx, |ui| {
            ui.horizontal_centered(|ui| {
                ui.add_space(10.0);
                let (running, txt) = {
                    let s = self.sh.lock().unwrap();
                    (s.running, if s.running { s.prog.title.clone() } else { self.status.clone() })
                };
                ui.label(RichText::new(txt).size(12.0).color(Color32::from_gray(150)));
                ui.add_space(ui.available_width() - 150.0);
                if running {
                    if ui.add(egui::Button::new("取消").small()).clicked() { self.cancel(); }
                } else if ui.add(egui::Button::new(RichText::new("开始").color(Color32::WHITE)).fill(Color32::from_rgb(0x3d, 0xae, 0xe9)).small()).clicked() {
                    self.start(ctx);
                }
            });
        });

        // 左侧导航
        egui::SidePanel::left("nav").resizable(false).exact_width(NAV_W).show(ctx, |ui| {
            ui.add_space(14.0);
            ui.vertical_centered(|ui| { ui.label(RichText::new(TITLE).heading().strong()); });
            ui.add_space(10.0);
            ui.add_space(8.0);
let items = [("🗜", "打包", Page::Package), ("🧾", "生成脚本", Page::Generate), ("⬇", "安装", Page::Install)];
            for (i, (ic, lb, pg)) in items.iter().enumerate() {
                if i == 2 { ui.add_space(180.0); }
                if App::nav_item(ui, ic, lb, matches!(self.page, pg), self.nav_h.get_mut(i).unwrap(), dt as f32) { self.page = *pg; }
            }
ui.with_layout(egui::Layout::bottom_up(egui::Align::Center), |ui| {
                ui.add_space(6.0);
                ui.label(RichText::new("v0.2.0 · Rust").size(10.5).color(Color32::from_gray(90)));
            });
        });

        egui::CentralPanel::default().show(ctx, |ui| {
            ui.add_space(10.0);
            match self.page {
                Page::Package => {
                    ui.label(RichText::new("打包").heading().strong());
                    ui.label(RichText::new("把主题目录打包为桌面可识别的图标主题归档").size(12.0).color(Color32::from_gray(140)));
                    ui.add_space(10.0);
                    egui::Grid::new("pkg").num_columns(2).spacing([10.0, 6.0]).show(ui, |ui| {
                        ui.label("格式"); egui::ComboBox::from_id_salt("pfmt").selected_text(["tar.gz","tar","tar.xz","tar.bz2","zip"][self.p_fmt]).show_ui(ui, |ui| {
                            for (i, n) in ["tar.gz","tar","tar.xz","tar.bz2","zip"].iter().enumerate() { ui.selectable_value(&mut self.p_fmt, i, *n); }
                        }); ui.end_row();
                        ui.label("压缩级别"); ui.add(egui::Slider::new(&mut self.p_level, -1..=9)); ui.end_row();
                        ui.label("压缩"); ui.checkbox(&mut self.p_comp, ""); ui.end_row();
                    });
                    ui.add_space(8.0);
                    App::path_row(ui, "源目录", &mut self.p_src, true);
                    App::path_row(ui, "输出归档", &mut self.p_out, false);
                    App::path_row(ui, "基准目录", &mut self.p_dir, true);
                }
                Page::Generate => {
                    ui.label(RichText::new("生成脚本").heading().strong());
                    ui.label(RichText::new("生成自包含 bash 安装器（载荷+校验+平台守卫）").size(12.0).color(Color32::from_gray(140)));
                    ui.add_space(10.0);
                    egui::Grid::new("gen").num_columns(2).spacing([10.0, 6.0]).show(ui, |ui| {
                        ui.label("布局"); egui::ComboBox::from_id_salt("glayout").selected_text(if self.g_layout == 0 { "local" } else { "bare" }).show_ui(ui, |ui| {
                            ui.selectable_value(&mut self.g_layout, 0, "local"); ui.selectable_value(&mut self.g_layout, 1, "bare");
                        }); ui.end_row();
                        ui.label("归档"); egui::ComboBox::from_id_salt("gfmt").selected_text(["tar.gz","tar","tar.xz","tar.bz2","zip"][self.g_fmt]).show_ui(ui, |ui| {
                            for (i, n) in ["tar.gz","tar","tar.xz","tar.bz2","zip"].iter().enumerate() { ui.selectable_value(&mut self.g_fmt, i, *n); }
                        }); ui.end_row();
                        ui.label("压缩"); ui.checkbox(&mut self.g_comp, ""); ui.end_row();
                        ui.label("系统目录"); ui.text_edit_singleline(&mut self.g_sys); ui.end_row();
                    });
                    ui.add_space(8.0);
                    App::path_row(ui, "主题目录", &mut self.g_src, true);
                    App::path_row(ui, "输出脚本", &mut self.g_out, false);
                }
                Page::Install => {
                    ui.label(RichText::new("安装").heading().strong());
                    ui.label(RichText::new("直接安装主题目录或归档").size(12.0).color(Color32::from_gray(140)));
                    ui.add_space(10.0);
                    App::path_row(ui, "主题/归档", &mut self.i_src, false);
                    egui::Grid::new("ins").num_columns(2).spacing([10.0, 6.0]).show(ui, |ui| {
                        ui.label("布局"); egui::ComboBox::from_id_salt("ilayout").selected_text(if self.i_layout == 0 { "local" } else { "bare" }).show_ui(ui, |ui| {
                            ui.selectable_value(&mut self.i_layout, 0, "local"); ui.selectable_value(&mut self.i_layout, 1, "bare");
                        }); ui.end_row();
                        ui.label("位置");
                        ui.vertical(|ui| {
                            ui.radio_value(&mut self.i_mode, 0, "~/.local/share/icons");
                            ui.radio_value(&mut self.i_mode, 1, "~/.icons");
                            ui.radio_value(&mut self.i_mode, 2, "/usr/local/share/icons");
                            ui.radio_value(&mut self.i_mode, 3, "自定义父目录");
                            if self.i_mode == 3 { ui.text_edit_singleline(&mut self.i_custom); }
                        }); ui.end_row();
                        ui.label("强制"); ui.checkbox(&mut self.i_force, "允许非 Linux / 覆盖写"); ui.end_row();
                    });
                }
            }
            ui.add_space(10.0);
            ui.separator();
            egui::ScrollArea::vertical().max_height(ui.available_height() - 120.0).show(ui, |ui| {
                let s = self.sh.lock().unwrap();
                for m in s.msgs.iter().rev().take(80) {
                    let c = match m.kind { MsgKind::Err => Color32::from_rgb(0xe7, 0x4c, 0x3c), MsgKind::Ok => Color32::from_rgb(0x27, 0xae, 0x60),
                                           MsgKind::Warn => Color32::from_rgb(0xf3, 0x9c, 0x1f), MsgKind::Log => Color32::from_gray(180) };
                    ui.label(RichText::new(&m.text).size(11.5).color(c));
                }
            });
        });

        // 模态进度弹窗
        let (active, pct, title, size, file) = {
            let s = self.sh.lock().unwrap();
            (s.prog.active || s.running, s.prog.pct, s.prog.title.clone(), s.prog.size.clone(), s.prog.file.clone())
        };
        self.dlg.tick_pct(ctx, pct as f64);
        self.dlg.show(ctx, active, &title, self.dlg.shown_pct, &size, &file, &mut self.cursor);
        let _ = (self.t0, &self.nav_hover);
    }
}

pub fn run_gui(args: Vec<String>) -> std::process::ExitCode {
    let sh = Arc::new(Mutex::new(Shared { msgs: Vec::new(), prog: Prog::default(), running: false }));
    let sh2 = sh.clone();
    progress::set_sink(Some(Box::new(GuiSink { sh: sh2 })));
    // 接管 eprint 日志到界面
    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_title(TITLE).with_inner_size([1000.0, 680.0])
            .with_min_inner_size([720.0, 480.0]).with_decorations(true).with_transparent(false),
        ..Default::default()
    };
    let sh3 = sh.clone();
    let r = eframe::run_native(TITLE, opts, Box::new(move |cc| {
        let _ = &cc;
        Ok(Box::new(App::new(sh3.clone())) as Box<dyn eframe::App>)
    }));
    if let Err(e) = r { eprintln!("GUI 启动失败: {e}"); return std::process::ExitCode::FAILURE; }
    let _ = args;
    std::process::ExitCode::SUCCESS
}
