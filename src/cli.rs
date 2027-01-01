//! CLI：参数面与 Python 版一致（prog="xcur-gen"、add_help=False 手工 USAGE）。

use crate::archive_formats as AF;
use crate::core::{self, Layout};
use crate::errors;
use crate::progress::{self, eprint};

const USAGE: &str = "\
用法: xcur-gen [选项] <主题目录>
  -o, --output FILE       生成自包含安装脚本（支持 @stdout/@fd:N）
  --layout local|bare     安装布局（默认 local）
  --no-comp               载荷不压缩（等价 tar）
  --archive FMT           归档格式（tar.gz|tar|tar.xz|tar.bz2|zip|tar.zst…）
  --level N               压缩级别 0-9
  --json                  JSON 行输出
  --force-log             即使 --json 也打印日志
  --install-mode          仅打印安装模式提示
  --install SRC           直接安装（目录或归档）
  --install-path DIR      安装到指定父目录/目录
  --system-install        安装到系统目录
  --force-install         允许非 Linux 安装
  --sys-dir DIR           系统图标目录（默认 /usr/local/share/icons）
  --wincur PACK           转换 Windows 光标包（需 win2xcur）
  --name NAME             主题名（--wincur/--package 推导）
  --package SRC           打包主题
  --package-dir DIR       打包基准目录（默认 .）
  --out-archive FILE      从安装脚本抠出内嵌归档
  -h, --help              帮助
  --gui                   图形界面（同进程拉起）
";

#[derive(Default)]
struct Args {
    src: Option<String>,
    output: Option<String>,
    layout: String,
    no_comp: bool,
    archive: Option<String>,
    level: Option<i32>,
    json: bool,
    force_log: bool,
    install_mode: bool,
    install: Option<String>,
    install_path: Option<String>,
    system_install: bool,
    force_install: bool,
    sys_dir: Option<String>,
    wincur: Option<String>,
    name: Option<String>,
    package: Option<String>,
    package_dir: String,
    out_archive: Option<String>,
    help: bool,
}

fn parse(argv: &[String]) -> Result<Args, i32> {
    let mut a = Args::default();
    a.layout = "local".into();
    let mut i = 0usize;
    let mut positional: Vec<String> = Vec::new();

    // 不用宏：宏体捕获不到外层的 i/argv，会触发宏卫生问题
    struct P<'a> { i: &'a mut usize, argv: &'a [String] }
    impl<'a> P<'a> {
        fn cur(&self) -> &'a str { self.argv[*self.i].as_str() }
        fn val(&mut self) -> Result<String, i32> {
            *self.i += 1;
            if *self.i >= self.argv.len() {
                eprint(&format!("{}缺少参数值: {}{}",
                    *progress::C_RED, self.cur(), *progress::C_RESET));
                return Err(2);
            }
            Ok(self.argv[*self.i].clone())
        }
    }

    let mut p = P { i: &mut i, argv };
    while *p.i < argv.len() {
        let k = p.cur().to_string();
        match k.as_str() {
            "-o" | "--output" => a.output = Some(p.val()?),
            "--layout" => a.layout = p.val()?,
            "--no-comp" => a.no_comp = true,
            "--archive" => a.archive = Some(p.val()?),
            "--level" => {
                let v = p.val()?;
                a.level = Some(v.parse().map_err(|_| { eprint("压缩级别须在 0-9"); 2 })?);
            }
            "--json" => a.json = true,
            "--force-log" => a.force_log = true,
            "--install-mode" => a.install_mode = true,
            "--install" => a.install = Some(p.val()?),
            "--install-path" => a.install_path = Some(p.val()?),
            "--system-install" => a.system_install = true,
            "--force-install" => a.force_install = true,
            "--sys-dir" => a.sys_dir = Some(p.val()?),
            "--wincur" => a.wincur = Some(p.val()?),
            "--name" => a.name = Some(p.val()?),
            "--package" => a.package = Some(p.val()?),
            "--package-dir" => a.package_dir = p.val()?,
            "--out-archive" => a.out_archive = Some(p.val()?),
            "-h" | "--help" => a.help = true,
            _ if k.starts_with('-') && k != "-" => {
                eprint(&format!("{}未知选项: {}{}", *progress::C_RED, k, *progress::C_RESET));
                return Err(2);
            }
            _ => positional.push(k),
        }
        *p.i += 1;
    }
    if positional.len() > 1 {
        eprint("只接受一个位置参数（主题目录）");
        return Err(2);
    }
    a.src = positional.pop();
    Ok(a)
}

pub fn run(argv: Option<Vec<String>>) -> i32 {
    let argv = argv.unwrap_or_else(|| std::env::args().skip(1).collect());
    let a = match parse(&argv) {
        Ok(x) => x,
        Err(c) => return c,
    };
    errors::reset_state();
    progress::set_output_flags(a.json, a.force_log);
    let sys_dir = a.sys_dir.clone().unwrap_or_else(|| core::SYSTEM_ICONS_DIR.into());

    if a.help {
        print!("{USAGE}");
        return 0;
    }
    if let Some(l) = Some(a.layout.as_str()) {
        if Layout::parse(l).is_err() {
            eprint(&format!("{}不支持的布局: {}{}", *progress::C_YELLOW, a.layout, *progress::C_RESET));
            return 2;
        }
    }
    if let Some(lv) = a.level {
        if !(0..=9).contains(&lv) {
            eprint("压缩级别须在 0-9");
            return 2;
        }
    }
    let pfmt = a.archive.clone().unwrap_or_else(|| if a.no_comp { "tar".into() } else { AF::STUB_DEFAULT.into() });
    let fmt = match AF::pick_format(&pfmt) {
        Ok(f) => f,
        Err(e) => { eprint(&format!("{}{}{}", *progress::C_RED, e, *progress::C_RESET)); return 2; }
    };
    if !AF::stream_accepts(&fmt) {
        eprint(&format!("{}格式 {} 不支持流式写出{}", *progress::C_RED, fmt.name, *progress::C_RESET));
        return 2;
    }

    // --wincur
    if let Some(wp) = a.wincur.clone() {
        if a.install.is_some() {
            eprint("--wincur 不能与 --install 同用");
            return 2;
        }
        let name = a.name.clone().unwrap_or_else(|| derive_wincur_name(&wp));
        let mode = if a.system_install { "system" } else { "user" };
        eprint(&format!("{}wincur: 转换 {} → {}（模式 {}）{}", *progress::C_CYAN, wp, name, mode, *progress::C_RESET));
        match crate::wincur::convert_wincur_to_theme(&wp, &name, a.install_path.as_deref()) {
            Ok(p) => { progress::emit_json(&serde_json::json!({"event":"result","wincur":p})); return 0; }
            Err(e) => { eprint(&format!("{}{}{}", *progress::C_RED, e, *progress::C_RESET)); return 1; }
        }
    }

    // --install
    if let Some(ins) = a.install.clone() {
        let layout = Layout::parse(&a.layout).unwrap();
        let argv_preview: Vec<String> = std::env::args().skip(1).collect();
        core::python_install(&ins, layout, a.install_path.as_deref(), a.system_install, &sys_dir, a.force_install, &argv_preview);
        return 0;
    }

    // --package
    if let Some(psrc) = a.package.clone() {
        let name = match a.name.as_deref() {
            Some(n) => n.to_string(),
            None => match crate::wincur::theme_name_from_index(std::path::Path::new(&psrc)) {
                Some(n) => n,
                None => {
                    let p = std::path::Path::new(&psrc);
                    let stem = p.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
                    crate::wincur::strip_archive_suffixes(&stem)
                }
            },
        };
        core::package_theme(&name, &a.package_dir, a.output.as_deref(), &pfmt, a.level);
        return 0;
    }

    // --install-mode
    if a.install_mode {
        eprint(&format!("安装模式: layout={} sys_dir={}", a.layout, sys_dir));
        return 0;
    }

    // --out-archive 仅配合 -o
    if a.out_archive.is_some() && a.output.is_none() {
        eprint("--out-archive 仅在 -o 模式下有效");
        return 2;
    }

    // 生成脚本
    let (src, out) = match (&a.src, &a.output) {
        (Some(s), Some(o)) => (s.clone(), o.clone()),
        _ => {
            print!("{USAGE}");
            return 1;
        }
    };
    if crate::meta::is_meta_name(&out) {
        eprint("-o 仅接受 @fd:N 元名之外的路径（@stdout 等不适用于脚本生成）");
        return 2;
    }
    let layout = Layout::parse(&a.layout).unwrap();
    core::generate(&src, layout, Some(out.as_str()), false, &sys_dir, a.system_install, a.force_install, &argv);
    if let Some(oa) = a.out_archive.as_deref() {
        core::write_out_archive(&out, Some(oa));
        eprint(&format!("{}已抠出归档: {}{}", *progress::C_GREEN, oa, *progress::C_RESET));
    }
    0
}

fn derive_wincur_name(p: &str) -> String {
    let stem = std::path::Path::new(p)
        .file_name()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default();
    let n = crate::wincur::strip_archive_suffixes(&stem);
    if n.is_empty() { "wincur-theme".into() } else { n }
}
