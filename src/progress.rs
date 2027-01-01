//! 彩色输出与进度汇报（纯 Rust，无第三方依赖）。
//!
//! 与 Python 版口径一致：
//! * `NO_COLOR` 或 `TERM=dumb` → 强制无色
//! * `FORCE_COLOR` / `MAKE_TERMERR` → 即使非 TTY 也上色
//! * `--json` 静默人类可读输出，除非 `--force-log`
//! * TTY 下双行进度条（BAR_WIDTH=20），非 TTY 降级为逐行打印

use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

use crate::errors;

pub const BAR_WIDTH: usize = 20;

static OPT_JSON: AtomicBool = AtomicBool::new(false);
static OPT_FORCE_LOG: AtomicBool = AtomicBool::new(false);

fn env_truthy(name: &str) -> bool {
    std::env::var(name)
        .ok()
        .map(|v| !v.trim().is_empty() && !matches!(v.trim().to_lowercase().as_str(), "0" | "no" | "false" | "off"))
        .unwrap_or(false)
}

fn color_enabled() -> bool {
    if env_truthy("NO_COLOR") {
        return false;
    }
    if std::env::var("TERM").as_deref() == Ok("dumb") {
        return false;
    }
    if env_truthy("FORCE_COLOR") || env_truthy("MAKE_TERMERR") {
        return true;
    }
    std::io::stderr().is_terminal()
}

fn c(on: bool, code: &'static str) -> &'static str {
    if on { code } else { "" }
}

#[allow(non_upper_case_globals)]
pub static C_RESET: &str = c(color_enabled(), "\x1b[0m");
#[allow(non_upper_case_globals)]
pub static C_BOLD: &str = c(color_enabled(), "\x1b[1m");
#[allow(non_upper_case_globals)]
pub static C_DIM: &str = c(color_enabled(), "\x1b[2m");
#[allow(non_upper_case_globals)]
pub static C_GREEN: &str = c(color_enabled(), "\x1b[32m");
#[allow(non_upper_case_globals)]
pub static C_CYAN: &str = c(color_enabled(), "\x1b[36m");
#[allow(non_upper_case_globals)]
pub static C_YELLOW: &str = c(color_enabled(), "\x1b[33m");
#[allow(non_upper_case_globals)]
pub static C_BLUE: &str = c(color_enabled(), "\x1b[34m");
#[allow(non_upper_case_globals)]
pub static C_MAGENTA: &str = c(color_enabled(), "\x1b[35m");
#[allow(non_upper_case_globals)]
pub static C_RED: &str = c(color_enabled(), "\x1b[31m");

pub fn set_output_flags(json_mode: bool, force_log: bool) {
    OPT_JSON.store(json_mode, Ordering::Relaxed);
    OPT_FORCE_LOG.store(force_log, Ordering::Relaxed);
}

pub fn opt_json() -> bool {
    OPT_JSON.load(Ordering::Relaxed)
}
pub fn opt_force_log() -> bool {
    OPT_FORCE_LOG.load(Ordering::Relaxed)
}

/// 人类可读输出 → stderr。`--json` 且未 `--force-log` 时静默。
pub fn eprint(msg: &str) {
    if opt_json() && !opt_force_log() {
        return;
    }
    let mut s = std::io::stderr().lock();
    let _ = s.write_all(msg.as_bytes());
    let _ = s.write_all(b"\n");
    let _ = s.flush();
}

pub fn emit_json(obj: &serde_json::Value) {
    if !opt_json() {
        return;
    }
    let mut out = std::io::stdout().lock();
    let _ = serde_json::to_writer(&mut out, obj);
    let _ = out.write_all(b"\n");
    let _ = out.flush();
}

/// 与 Python `shlex.quote` 对齐的保守引用；xcur-gen 的 quote_name 规则。
pub fn quote_name(name: &str) -> String {
    if name.is_empty() {
        return String::new();
    }
    if name.chars().any(|c| c.is_control() || c == '\x7f') {
        return shlex_quote(name);
    }
    let mut out = String::with_capacity(name.len());
    for ch in name.chars() {
        if ch == ' ' {
            out.push_str("\\ ");
        } else if r#"!"$&'()*;<>?[]`{|}~"#.contains(ch) {
            out.push('\\');
            out.push(ch);
        } else {
            out.push(ch);
        }
    }
    out
}

fn shlex_quote(s: &str) -> String {
    if s.chars().all(|c| matches!(c, 'a'..='z' | 'A'..='Z' | '0'..='9' | '_' | '-' | '.' | '/' | ':' | '=' | '@' | '%' | '+' | ',')) && !s.is_empty() {
        s.to_string()
    } else {
        format!("'{}'", s.replace('\'', "'\\''"))
    }
}

pub fn tty_interactive() -> bool {
    if opt_json() && !opt_force_log() {
        return false;
    }
    if !std::io::stderr().is_terminal() {
        return false;
    }
    if std::env::var("TERM").as_deref() == Ok("dumb") {
        return false;
    }
    true
}

#[cfg(unix)]
fn terminal_size() -> (usize, usize) {
    unsafe {
        let mut ws: libc_winsize = std::mem::zeroed();
        if libc_ioctl(&mut ws) == 0 {
            (ws.ws_col as usize, ws.ws_row as usize)
        } else {
            (80, 24)
        }
    }
}
#[cfg(unix)]
#[repr(C)]
struct libc_winsize {
    ws_row: u16,
    ws_col: u16,
    ws_xpixel: u16,
    ws_ypixel: u16,
}
#[cfg(unix)]
unsafe fn libc_ioctl(ws: *mut libc_winsize) -> i32 {
    extern "C" {
        fn ioctl(fd: i32, req: libc_ulong, out: *mut libc_winsize) -> i32;
    }
    type libc_ulong = usize;
    const TIOCGWINSZ: usize = 0x5413;
    ioctl(2, TIOCGWINSZ, ws)
}
#[cfg(not(unix))]
fn terminal_size() -> (usize, usize) {
    (80, 24)
}

/// 可替换的进度接收端。GUI 装入自己的实现即可重定向；默认 TTY/纯文本。
pub trait ProgressSink: Send + Sync {
    fn set_total(&self, total: u64);
    fn discovered(&self, name: &str, size: u64);
    fn completed(&self, name: &str, size: u64);
    fn touch(&self, name: &str);
    fn finish(&self);
}

/// 进程级当前进度接收端（GUI 嵌入点，取代 Python 的 monkey-patch）。
static SINK: Mutex<Option<Box<dyn ProgressSink>>> = Mutex::new(None);

pub fn set_sink(sink: Option<Box<dyn ProgressSink>>) {
    *SINK.lock().unwrap() = sink;
}

fn with_sink<R>(f: impl FnOnce(&dyn ProgressSink) -> R) -> Option<R> {
    let g = SINK.lock().unwrap();
    g.as_deref().map(f)
}

/// 终端进度条。GUI 模式下不会被构造（GUI 装 SINK）。
pub struct Progress {
    pub interactive: bool,
    pub total_bytes: u64,
    pub done_bytes: u64,
    pub cur_name: String,
    pub last: f64,
    pub finished: bool,
    pub started: bool,
    pub w: usize,
    pub h: usize,
}

impl Progress {
    pub fn new(interactive: bool) -> Self {
        let (w, h) = terminal_size();
        Self {
            interactive,
            total_bytes: 0,
            done_bytes: 0,
            cur_name: String::new(),
            last: 0.0,
            finished: false,
            started: false,
            w,
            h,
        }
    }

    fn pct(&self) -> f64 {
        if self.total_bytes > 0 {
            (self.done_bytes as f64 / self.total_bytes as f64 * 100.0).min(100.0)
        } else {
            0.0
        }
    }

    pub fn human(b: u64) -> String {
        let mut f = b as f64;
        for u in ['B', 'K', 'M', 'G', 'T'] {
            if f < 1024.0 || u == 'T' {
                if u == 'B' {
                    return format!("{:.0}{}", f, u);
                }
                let s = format!("{:.1}{}", f, u);
                let s = s.trim_end_matches('0').trim_end_matches('.').to_string();
                return s;
            }
            f /= 1024.0;
        }
        format!("{:.1}T", f)
    }

    fn bar(&self) -> String {
        let pct = self.pct();
        if self.total_bytes > 0 {
            let filled = (BAR_WIDTH as f64 * pct / 100.0) as usize;
            let empty = BAR_WIDTH - filled;
            format!(
                "{}{}{}{}{}{} {:5.1}%{}  {}{}/{}{}",
                C_GREEN,
                "#".repeat(filled),
                C_RESET,
                C_DIM,
                "-".repeat(empty),
                C_RESET,
                pct,
                C_RESET,
                C_DIM,
                Self::human(self.done_bytes),
                Self::human(self.total_bytes),
                C_RESET
            )
        } else {
            format!("[{}{}{}] {}{:5.1}?%{}", C_DIM, "-".repeat(BAR_WIDTH), C_RESET, C_DIM, 0.0, C_RESET)
        }
    }

    fn fit(&self, s: &str) -> String {
        let room = self.w.max(8).saturating_sub(1);
        if s.len() <= room {
            s.to_string()
        } else {
            format!("...{}", &s[s.len() - (room - 3).min(s.len())..])
        }
    }

    fn draw(&mut self, name: &str, force: bool) {
        if self.finished {
            return;
        }
        if !self.interactive {
            if force {
                let disp = quote_name(if name.is_empty() { &self.cur_name } else { name });
                eprint(&format!(
                    "{}{}{}  {}{:3.0}%{}  {}{}/{}{}",
                    C_MAGENTA,
                    disp,
                    C_RESET,
                    C_CYAN,
                    self.pct(),
                    C_RESET,
                    C_DIM,
                    Self::human(self.done_bytes),
                    Self::human(self.total_bytes),
                    C_RESET
                ));
            }
            return;
        }
        let now = std::time::Instant::now();
        let t = now.elapsed().as_secs_f64();
        if !force && (t - self.last < 0.05) {
            return;
        }
        self.last = t;
        if name.is_empty() {
            self.cur_name = name.to_string();
        }
        let disp = self.fit(&quote_name(&self.cur_name));
        let mut err = std::io::stderr().lock();
        if !self.started {
            let _ = err.write_all(b"\x1b[?25l\n\n");
            let _ = err.flush();
            self.started = true;
        }
        let r1 = self.h.saturating_sub(1);
        let r2 = self.h;
        let _ = write!(err, "\x1b[{};0H\r{}\x1b[K", r1, self.bar());
        let _ = write!(err, "\x1b[{};0H\r{}{}{}\x1b[K", r2, C_YELLOW, disp, C_RESET);
        let _ = write!(err, "\x1b[{};0H", r1);
        let _ = err.flush();
    }

    pub fn set_total(&mut self, total: u64) {
        self.total_bytes = total;
        if with_sink(|s| s.set_total(total)).is_none() {
            emit_json(&serde_json::json!({"event":"start","total_bytes":total}));
        }
    }

    pub fn discovered(&mut self, n: &str, size: u64) {
        self.cur_name = n.to_string();
        if with_sink(|s| s.discovered(n, size)).is_none() {
            self.draw(n, false);
        }
    }

    pub fn completed(&mut self, n: &str, size: u64) {
        self.done_bytes += size;
        self.cur_name = n.to_string();
        if with_sink(|s| { s.completed(n, size); }).is_none() {
            emit_json(&serde_json::json!({
                "event":"file","file":n,"size":size,
                "done_bytes":self.done_bytes,"total_bytes":self.total_bytes,
                "ratio":(self.pct()/100.0 * 10000.0).round() / 10000.0
            }));
            self.draw(n, true);
        }
    }

    pub fn touch(&mut self, n: &str) {
        self.cur_name = n.to_string();
        if with_sink(|s| s.touch(n)).is_none() {
            self.draw(n, false);
        }
    }

    pub fn finish(&mut self) {
        if self.finished {
            return;
        }
        self.finished = true;
        if with_sink(|s| s.finish()).is_some() {
            return;
        }
        emit_json(&serde_json::json!({
            "event":"done","done_bytes":self.done_bytes,"total_bytes":self.total_bytes,
            "ratio":(self.pct()/100.0 * 10000.0).round() / 10000.0
        }));
        if !self.interactive || !self.started {
            return;
        }
        let r1 = self.h.saturating_sub(1);
        let r2 = self.h;
        let mut err = std::io::stderr().lock();
        let _ = write!(err, "\x1b[{};0H\x1b[K\x1b[{};0H\x1b[K", r1, r2);
        let _ = write!(err, "\x1b[{};0H\x1b[?25h", r1);
        let _ = err.flush();
    }
}

impl Drop for Progress {
    fn drop(&mut self) {
        if !self.finished {
            self.finish();
        }
    }
}
