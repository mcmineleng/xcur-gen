//! 全局错误 / 取消 / 清理状态。与 Python 版 `errors.py` 语义一致：
//! * `INTERRUPTED` 由 SIGINT / GUI 取消置位，各长循环轮询它
//! * `CLEANUP_DIRS` 注册的临时目录在退出 / 取消 / die 时递归删除
//! * `die` 打印红字、发 `{"event":"error"}`、清理后以给定码退出

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

use crate::progress;

static INTERRUPTED: AtomicBool = AtomicBool::new(false);
static CLEANUP_DIRS: Mutex<Vec<String>> = Mutex::new(Vec::new());
static PROGRESS_FINISHED: AtomicBool = AtomicBool::new(false);

pub fn reset_state() {
    INTERRUPTED.store(false, Ordering::SeqCst);
    PROGRESS_FINISHED.store(false, Ordering::SeqCst);
    CLEANUP_DIRS.lock().unwrap().clear();
}

pub fn interrupted() -> bool {
    INTERRUPTED.load(Ordering::SeqCst)
}

pub fn set_interrupted(v: bool) {
    INTERRUPTED.store(v, Ordering::SeqCst);
}

pub fn register_cleanup_dir(p: impl Into<String>) {
    CLEANUP_DIRS.lock().unwrap().push(p.into());
}

pub fn unregister_cleanup_dir(p: &str) {
    CLEANUP_DIRS.lock().unwrap().retain(|x| x != p);
}

pub fn cleanup_all() {
    let mut g = CLEANUP_DIRS.lock().unwrap();
    for d in g.drain(..) {
        let _ = std::fs::remove_dir_all(&d);
    }
}

/// 供信号处理器调用：只做 async-signal-safe 之外的最小工作（进程即将退出）。
pub fn on_ctrl_c() {
    INTERRUPTED.store(true, Ordering::SeqCst);
    progress::emit_json(&serde_json::json!({"event":"cancel"}));
    mark_progress_finished();
    cleanup_all();
    progress::eprint(&format!("{}已取消 (Ctrl+C){}", *progress::C_YELLOW, *progress::C_RESET));
    std::process::exit(130);
}

pub fn mark_progress_finished() {
    PROGRESS_FINISHED.store(true, Ordering::SeqCst);
}

pub fn progress_finished() -> bool {
    PROGRESS_FINISHED.load(Ordering::SeqCst)
}

#[cfg(unix)]
pub fn install_signal_handlers() {
    use std::os::raw::c_int;
    extern "C" fn handler(_sig: c_int) {
        on_ctrl_c();
    }
    unsafe {
        libc_signal(SIGINT, handler as usize);
        libc_signal(SIGPIPE, SIG_DFL);
    }
}

#[cfg(unix)]
use std::os::raw::c_int;
#[cfg(unix)]
const SIGINT: c_int = 2;
#[cfg(unix)]
const SIGPIPE: c_int = 13;
#[cfg(unix)]
const SIG_DFL: usize = 0;

#[cfg(unix)]
unsafe fn libc_signal(sig: c_int, h: usize) {
    extern "C" {
        fn signal(sig: c_int, h: usize) -> usize;
    }
    let _ = signal(sig, h);
}

#[cfg(not(unix))]
pub fn install_signal_handlers() {
    // Windows：由 ctrl-c 的默认行为与 GUI 取消按钮接管
}

/// 打印错误并退出。退出码与 Python 版一致（1 通用错误 / 2 参数 / 13 权限 / 130 取消）。
pub fn die(msg: &str, code: i32) -> ! {
    progress::emit_json(&serde_json::json!({"event":"error","message":msg}));
    mark_progress_finished();
    cleanup_all();
    progress::eprint(&format!("{}{}{}", *progress::C_RED, msg, *progress::C_RESET));
    std::process::exit(code);
}
