//! xcur-gen —— 自包含 Xcursor 光标主题安装器生成器 / 安装器 / 打包器（Rust 版）。
//!
//! 入口：解析 CLI，非 GUI 模式调用 `cli::run`，`--gui` 走 `gui::run_gui`。
//! 本文件不含业务逻辑，只做进程级装配（信号、退出码、GUI 开关）。

use std::process::ExitCode;

mod cli;
mod core;
mod errors;
mod meta;
mod progress;
mod theme;
mod wincur;

#[cfg(feature = "gui")]
mod gui;

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    #[cfg(feature = "gui")]
    if argv.iter().any(|a| a == "--gui") {
        let rest: Vec<String> = argv.into_iter().filter(|a| a != "--gui").collect();
        return ExitCode::from(gui::run_gui(rest) as u8);
    }
    errors::install_signal_handlers();
    let rc = cli::run(Some(argv));
    ExitCode::from(rc as u8)
}
