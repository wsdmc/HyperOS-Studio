#![cfg_attr(windows, windows_subsystem = "windows")]

mod engine;
mod gui;
mod media;
mod mpkg;
mod package;

use clap::{Parser, Subcommand};
use engine::{Action, Config, Event};
use std::sync::{atomic::AtomicBool, mpsc, Arc};

#[derive(Parser)]
#[command(version, about = "OnePlus 13 · HyperOS 4 离线构建器，Rust GUI / CLI")]
struct Cli {
    #[command(subcommand)]
    action: Option<Commands>,
    #[arg(long, global = true)]
    base: Option<String>,
    #[arg(long, global = true)]
    donor: Option<String>,
    #[arg(long, global = true)]
    out: Option<String>,
    #[arg(long, global = true)]
    cache: Option<String>,
    #[arg(long, global = true)]
    runtime: Option<String>,
    #[arg(long, global = true)]
    memory_mb: Option<u32>,
    #[arg(long, global = true)]
    cpus: Option<u32>,
    #[arg(long, global = true)]
    keep_work: bool,
    #[arg(long, global = true, value_parser = ["auto", "native", "whpx", "tcg"])]
    accelerator: Option<String>,
    /// 自定义三分区统一安全补丁日期（YYYY-MM-DD，例如 2026-12-01；留空默认取三分区最大日期）
    #[arg(long, global = true)]
    security_patch_date: Option<String>,
}

#[derive(Subcommand)]
enum Commands {
    /// 打开桌面界面
    Gui { #[arg(long, hide = true)] smoke: bool },
    /// 完整自动 patch、策略与五分区 IMG
    Build,
    /// 诊断内置运行环境
    Diagnose,
    /// 扫描已解包输入并估算各卷空间
    Estimate,
    /// 从 --out 中已归属本工具的失败/取消作业继续
    Resume,
    /// 查看内置运行环境与补丁版本清单
    Inventory,
    /// 清理已成功作业的临时盘（保留 IMG 与日志）
    Cleanup,
    /// 开发封包：把运行环境嵌入当前 Rust EXE
    Package { #[arg(long)] source: String, #[arg(long)] output: String },
    /// 导出当前包内运行环境到 --cache
    Extract,
}

fn attach_console() {
    #[cfg(windows)]
    unsafe { windows_sys::Win32::System::Console::AttachConsole(u32::MAX); }
}

fn main() {
    if std::env::args_os().len() > 1 { attach_console(); }
    let cli = Cli::parse();
    let mut config = Config::default();
    if let Some(v) = cli.base { config.base = v; }
    if let Some(v) = cli.donor { config.donor = v; }
    if let Some(v) = cli.out { config.out = v; }
    if let Some(v) = cli.cache { config.cache = v; }
    if let Some(v) = cli.memory_mb { config.memory_mb = v; }
    if let Some(v) = cli.cpus { config.cpus = v; }
    if let Some(v) = cli.accelerator { config.accelerator = v; }
    if let Some(v) = cli.security_patch_date {
        let trimmed = v.trim();
        config.security_patch_date = if trimmed.is_empty() { None } else { Some(trimmed.to_owned()) };
    }
    config.keep_work = cli.keep_work;
    if let Some(runtime) = cli.runtime { std::env::set_var("OP13_RUNTIME", runtime); }
    let result = match cli.action {
        None | Some(Commands::Gui { smoke: false }) => gui::run(config, false).map_err(|e| anyhow::anyhow!(e.to_string())),
        Some(Commands::Gui { smoke: true }) => gui::run(config, true).map_err(|e| anyhow::anyhow!(e.to_string())),
        Some(Commands::Package { source, output }) => package::build(std::path::Path::new(&source), std::path::Path::new(&output)),
        Some(Commands::Inventory) => package::inventory().and_then(|v| { println!("{}", serde_json::to_string_pretty(&v)?); Ok(()) }),
        Some(Commands::Extract) => package::ensure_runtime(std::path::Path::new(&config.cache), |_| {}).map(|p| println!("{}", p.display())),
        Some(Commands::Cleanup) => engine::cleanup_cli(&config),
        Some(action) => {
            let action = match action {
                Commands::Build => Action::Build,
                Commands::Diagnose => Action::Diagnose,
                Commands::Estimate => Action::Estimate,
                Commands::Resume => Action::Resume,
                _ => unreachable!(),
            };
            let (tx, rx) = mpsc::channel();
            let cancel = Arc::new(AtomicBool::new(false));
            let signal = cancel.clone();
            let _ = ctrlc::set_handler(move || { signal.store(true, std::sync::atomic::Ordering::SeqCst); });
            let worker = std::thread::spawn(move || engine::run(config, action, tx, cancel));
            let mut ok = false;
            for event in rx {
                match event {
                    Event::Log(text) => println!("{text}"),
                    Event::Phase(label) => println!("阶段: {label}"),
                    Event::SecurityPatch(report) => {
                        for part in ["system", "product", "vendor"] {
                            let row = &report["partitions"][part];
                            println!("安全补丁 {part}: {} → {}", row["before"].as_str().unwrap_or("—"), row["after"].as_str().unwrap_or("—"));
                        }
                    }
                    Event::Space { used, remaining, reclaimable } => println!("空间: 已占用 {:.2} GiB · 预计还需 {:.2} GiB · 可回收 {:.2} GiB", used as f64 / 1073741824.0, remaining as f64 / 1073741824.0, reclaimable as f64 / 1073741824.0),
                    Event::Artifact { path, bytes } => println!("产物: {path} · {bytes} bytes"),
                    Event::Finished { success, message } => { ok = success; println!("{message}"); }
                }
            }
            match worker.join() {
                Err(_) => Err(anyhow::anyhow!("构建线程异常退出；详见输出目录 terminal.log / job.json")),
                Ok(()) if ok => Ok(()),
                Ok(()) => Err(anyhow::anyhow!("作业未完成；详见输出目录 terminal.log / job.json")),
            }
        }
    };
    if let Err(error) = result { eprintln!("停止: {error:#}"); std::process::exit(1); }
}
