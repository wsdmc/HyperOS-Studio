//! Native, offline desktop interface for the shared porting engine.

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use eframe::egui::{
    self, Align, Color32, CornerRadius, FontFamily, FontId, Layout, Margin, RichText, Sense,
    Stroke, TextStyle, Ui, Vec2,
};

use crate::engine::{self, Action, Config, Event};
use crate::media::{self, VideoWallpaper, WallpaperSource};

#[path = "gui_visuals.rs"]
mod visuals;

#[path = "gui_security_patch.rs"]
mod security_patch;

const BACKGROUND: Color32 = Color32::from_rgb(218, 230, 244);
const CARD: Color32 = Color32::from_rgb(246, 249, 254);
const FIELD: Color32 = Color32::from_rgb(251, 253, 255);
const BORDER: Color32 = Color32::from_rgb(196, 208, 226);
const TEXT: Color32 = Color32::from_rgb(26, 38, 58);
const SECONDARY: Color32 = Color32::from_rgb(62, 77, 100);
const MUTED: Color32 = Color32::from_rgb(82, 97, 120);
const ACCENT: Color32 = Color32::from_rgb(38, 98, 204);
const ACCENT_FILL: Color32 = Color32::from_rgb(36, 100, 214);
const GOOD: Color32 = Color32::from_rgb(20, 114, 83);
const WARNING: Color32 = Color32::from_rgb(140, 86, 14);
const ERROR: Color32 = Color32::from_rgb(176, 48, 72);
const LOG_LIMIT: usize = 6_000;
const LOG_LINE_LIMIT: usize = 8_192;
const LOG_BYTE_LIMIT: usize = 16 * 1_024 * 1_024;
const EVENT_BATCH: usize = 1_024;
const IMAGES: [&str; 5] = [
    "system.img",
    "system_ext.img",
    "product.img",
    "vendor.img",
    "odm.img",
];
const STAGES: [&str; 6] = [
    "准备运行环境",
    "导入原包",
    "应用适配",
    "合并策略",
    "打包镜像",
    "清理临时文件",
];

/// Launch the native UI. Smoke mode closes an idle window after fifteen seconds.
pub fn run(config: Config, smoke: bool) -> eframe::Result<()> {
    fn options(renderer: eframe::Renderer) -> eframe::NativeOptions {
        eframe::NativeOptions {
            viewport: egui::ViewportBuilder::default()
                .with_title("HyperOS 4 · 一加 13 自动移植")
                .with_inner_size([1_320.0, 740.0])
                .with_min_inner_size([700.0, 500.0])
                .with_decorations(false),
            renderer,
            multisampling: 0,
            ..Default::default()
        }
    }
    let renderer = if std::env::var("OP13_UI_RENDERER").is_ok_and(|renderer| renderer.eq_ignore_ascii_case("glow")) {
        eframe::Renderer::Glow
    } else {
        eframe::Renderer::Wgpu
    };
    let fallback_config = copy_config(&config);
    let result = eframe::run_native("OnePlus 13 HyperOS 4", options(renderer), Box::new(move |cc| Ok(Box::new(PortApp::new(cc, config, smoke)))));
    if renderer == eframe::Renderer::Wgpu {
        if let Err(error) = result {
            eprintln!("WGPU desktop initialization failed; trying the opaque OpenGL renderer: {error}");
            return eframe::run_native("OnePlus 13 HyperOS 4", options(eframe::Renderer::Glow), Box::new(move |cc| Ok(Box::new(PortApp::new(cc, fallback_config, smoke)))));
        }
        Ok(())
    } else {
        result
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Operation {
    Build,
    Diagnose,
    Estimate,
    Resume,
}

impl Operation {
    fn action(self) -> Action {
        match self {
            Self::Build => Action::Build,
            Self::Diagnose => Action::Diagnose,
            Self::Estimate => Action::Estimate,
            Self::Resume => Action::Resume,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Build => "构建镜像",
            Self::Diagnose => "环境诊断",
            Self::Estimate => "空间估算",
            Self::Resume => "继续构建",
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum TaskState {
    Idle,
    Running,
    Cancelling,
    Succeeded,
    Failed,
    Cancelled,
}

impl TaskState {
    fn active(self) -> bool {
        matches!(self, Self::Running | Self::Cancelling)
    }

    fn color(self) -> Color32 {
        match self {
            Self::Idle => SECONDARY,
            Self::Running => ACCENT,
            Self::Cancelling => WARNING,
            Self::Succeeded => GOOD,
            Self::Failed => ERROR,
            Self::Cancelled => WARNING,
        }
    }
}

#[derive(Clone, Copy)]
enum DirectoryField {
    Base,
    Donor,
    Output,
    Cache,
}

impl DirectoryField {
    fn dialog_title(self) -> &'static str {
        match self {
            Self::Base => "选择已解包的一加 ColorOS17 目录",
            Self::Donor => "选择已解包的小米 HyperOS 4 目录",
            Self::Output => "选择镜像输出目录",
            Self::Cache => "选择共享缓存目录",
        }
    }
}

enum UiEvent {
    DirectoryPicked(DirectoryField, Option<PathBuf>),
    LogExported(Result<Option<PathBuf>, String>, bool),
    BackgroundLoaded { request: u64, preset: visuals::ThemePreset, dark: bool, reset_crop: bool, result: Result<Option<LoadedWallpaper>, String> },
}

struct LoadedWallpaper {
    path: PathBuf,
    label: String,
    image: egui::ColorImage,
    video: Option<VideoWallpaper>,
}

fn read_wallpaper(path: PathBuf) -> Result<LoadedWallpaper, String> {
    let source = media::load_wallpaper(&path)?;
    match source {
        WallpaperSource::Image { image, label, .. } => Ok(LoadedWallpaper { path, label, image, video: None }),
        source @ WallpaperSource::Video { .. } => {
            let label = match &source { WallpaperSource::Video { label, .. } => label.clone(), _ => unreachable!() };
            let mut video = VideoWallpaper::from_source(path.clone(), source)?;
            let deadline = Instant::now() + Duration::from_secs(10);
            loop {
                if let Some(image) = video.poll_latest() {
                    video.set_paused(true);
                    return Ok(LoadedWallpaper { path, label, image, video: Some(video) });
                }
                if let Some(error) = video.status().error { video.close(); return Err(error); }
                if Instant::now() >= deadline { video.close(); return Err("视频未能及时提供画面，请选择另一段视频。".into()); }
                std::thread::sleep(Duration::from_millis(20));
            }
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum LogLevel {
    Info,
    Warning,
    Error,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum LogFilter {
    All,
    Warnings,
    Errors,
}

impl LogFilter {
    fn label(self) -> &'static str {
        match self {
            Self::All => "全部级别",
            Self::Warnings => "警告与错误",
            Self::Errors => "仅错误",
        }
    }

    fn matches(self, level: LogLevel) -> bool {
        match self {
            Self::All => true,
            Self::Warnings => level != LogLevel::Info,
            Self::Errors => level == LogLevel::Error,
        }
    }
}

struct LogLine {
    sequence: u64,
    text: String,
    search: String,
    level: LogLevel,
}

struct Artifact {
    path: String,
    bytes: u64,
}

#[derive(Clone, Copy)]
struct Space {
    used: u64,
    remaining: u64,
    reclaimable: u64,
}

#[derive(Clone, Copy)]
enum NoticeTone { Info, Success, Warning, Error }

impl NoticeTone {
    fn color(self, palette: visuals::Palette) -> Color32 {
        match self { Self::Info => palette.accent, Self::Success => palette.good, Self::Warning => palette.warning, Self::Error => palette.error }
    }
}

struct Notice {
    text: String,
    tone: NoticeTone,
    until: Instant,
}

struct PathResponse {
    browse: bool,
    edited: bool,
    lost_focus: bool,
}

struct PortApp {
    config: Config,
    state: TaskState,
    operation: Option<Operation>,
    expects_images: bool,
    phase: String,
    reached: [bool; 6],
    current_stage: Option<usize>,
    image_build_complete: bool,
    result_message: String,
    started: Option<Instant>,
    elapsed_at_finish: Option<Duration>,
    worker: Option<JoinHandle<()>>,
    events: Option<mpsc::Receiver<Event>>,
    cancel: Arc<AtomicBool>,
    received_finished: bool,
    space: Option<Space>,
    artifacts: Vec<Artifact>,
    artifact_output: String,
    security_patch: security_patch::PatchDates,
    logs: VecDeque<LogLine>,
    log_bytes: usize,
    log_sequence: u64,
    log_source: PathBuf,
    log_search: String,
    log_filter: LogFilter,
    logs_open: bool,
    follow_logs: bool,
    ui_events: mpsc::Receiver<UiEvent>,
    ui_sender: mpsc::Sender<UiEvent>,
    dialog_busy: bool,
    resume_available: bool,
    soft_effects: bool,
    motion: bool,
    advanced_open: bool,
    expanded_stages: bool,
    compact_settings: bool,
    compact_logs: bool,
    appearance: visuals::AppearanceSettings,
    background_busy: bool,
    background_request: u64,
    active_dark: bool,
    active_preset: visuals::ThemePreset,
    active_background: Option<String>,
    background_label: String,
    video: Option<VideoWallpaper>,
    video_error_shown: bool,
    video_last_upload: Instant,
    appearance_open: bool,
    appearance_save_at: Option<Instant>,
    materials: visuals::Materials,
    capture: visuals::CaptureRecorder,
    close_dialog: bool,
    close_after_task: bool,
    allow_close: bool,
    smoke_deadline: Option<Instant>,
    notice: Option<Notice>,
}

impl PortApp {
    fn new(cc: &eframe::CreationContext<'_>, config: Config, smoke: bool) -> Self {
        configure_fonts(&cc.egui_ctx);
        let mut appearance = if cc.winit_window().is_some() { visuals::AppearanceSettings::load() } else { visuals::AppearanceSettings::default() };
        if let Ok(key) = std::env::var("OP13_UI_TEST_PRESET") {
            if let Some(preset) = visuals::ThemePreset::from_key(&key) {
                appearance.preset = preset;
                if appearance.theme != visuals::ThemeMode::System {
                    appearance.theme = if preset.preferred_dark() { visuals::ThemeMode::Dark } else { visuals::ThemeMode::Light };
                }
            }
        }
        if let Ok(mode) = std::env::var("OP13_UI_TEST_THEME") {
            appearance.theme = match mode.as_str() { "light" => visuals::ThemeMode::Light, "dark" => visuals::ThemeMode::Dark, "system" => visuals::ThemeMode::System, _ => appearance.theme };
        }
        visuals::set_preset(&cc.egui_ctx, appearance.preset);
        configure_style(&cc.egui_ctx);
        cc.egui_ctx.set_theme(appearance.theme.preference());
        let active_dark = cc.egui_ctx.theme() == egui::Theme::Dark;
        let active_preset = appearance.preset;
        let mut initial_zoom = appearance.zoom;
        if let Ok(zoom) = std::env::var("OP13_UI_TEST_ZOOM") {
            if let Ok(zoom) = zoom.parse::<f32>() {
                if (0.5..=2.0).contains(&zoom) { initial_zoom = zoom; }
            }
        }
        cc.egui_ctx.set_zoom_factor(initial_zoom);
        visuals::fit_initial_window(cc, initial_zoom);
        let materials = visuals::Materials::new(cc);
        let (ui_sender, ui_events) = mpsc::channel();
        let resume_available = Path::new(&config.out).join("job.json").is_file();
        let log_source = Path::new(&config.out).join("terminal.log");
        let mut app = Self {
            config,
            state: TaskState::Idle,
            operation: None,
            expects_images: false,
            phase: String::new(),
            reached: [false; 6],
            current_stage: None,
            image_build_complete: false,
            result_message: String::new(),
            started: None,
            elapsed_at_finish: None,
            worker: None,
            events: None,
            cancel: Arc::new(AtomicBool::new(false)),
            received_finished: false,
            space: None,
            artifacts: Vec::new(),
            artifact_output: String::new(),
            security_patch: Default::default(),
            logs: VecDeque::with_capacity(LOG_LIMIT),
            log_bytes: 0,
            log_sequence: 0,
            log_source,
            log_search: String::new(),
            log_filter: LogFilter::All,
            logs_open: true,
            follow_logs: true,
            ui_events,
            ui_sender,
            dialog_busy: false,
            resume_available,
            soft_effects: appearance.glass,
            motion: appearance.motion,
            advanced_open: false,
            expanded_stages: false,
            compact_settings: false,
            compact_logs: false,
            appearance,
            background_busy: false,
            background_request: 0,
            active_dark,
            active_preset,
            active_background: None,
            background_label: active_preset.backdrop_label(active_dark),
            video: None,
            video_error_shown: false,
            video_last_upload: Instant::now(),
            appearance_open: std::env::var_os("OP13_UI_TEST_APPEARANCE").is_some(),
            appearance_save_at: None,
            materials,
            capture: visuals::CaptureRecorder::new(),
            close_dialog: false,
            close_after_task: false,
            allow_close: false,
            smoke_deadline: smoke.then(|| Instant::now() + Duration::from_secs(15)),
            notice: None,
        };
        let background = std::env::var_os("OP13_UI_TEST_BACKGROUND").map(PathBuf::from)
            .or_else(|| app.appearance.scene(active_dark).path.as_ref().map(PathBuf::from));
        if let Some(path) = background { app.load_background(path, cc.egui_ctx.clone(), false); }
        app
    }

    fn busy(&self) -> bool {
        self.state.active() || self.worker.as_ref().is_some_and(|worker| !worker.is_finished())
    }

    fn notice(&mut self, text: impl Into<String>, color: Color32) {
        // Resolve a semantic tone now; its displayed color follows later changes.
        let palette = visuals::Palette::for_preset(self.active_preset, self.active_dark);
        let tone = if color == ERROR || color == palette.error { NoticeTone::Error }
            else if color == WARNING || color == palette.warning { NoticeTone::Warning }
            else if color == GOOD || color == palette.good { NoticeTone::Success } else { NoticeTone::Info };
        self.notice = Some(Notice {
            text: text.into(),
            tone,
            until: Instant::now() + Duration::from_secs(8),
        });
    }

    fn refresh_resume(&mut self) {
        self.resume_available = Path::new(&self.config.out).join("job.json").is_file();
    }

    fn preflight(&self, operation: Operation) -> Result<(), String> {
        if self.config.out.trim().is_empty() {
            return Err("请选择镜像输出目录。".into());
        }
        if self.config.cache.trim().is_empty() {
            return Err("请在高级设置中选择共享缓存目录。".into());
        }
        if matches!(operation, Operation::Build | Operation::Estimate) {
            for (name, value) in [
                ("一加 ColorOS17", &self.config.base),
                ("小米 HyperOS 4", &self.config.donor),
            ] {
                if value.trim().is_empty() || !Path::new(value).is_dir() {
                    return Err(format!("{name}目录不存在，请选择已解包的底包目录。"));
                }
            }
        }
        if operation == Operation::Resume && !Path::new(&self.config.out).join("job.json").is_file() {
            return Err("所选输出目录中没有可恢复任务记录。".into());
        }
        Ok(())
    }

    fn start(&mut self, operation: Operation, ctx: &egui::Context) {
        if self.busy() || self.dialog_busy {
            return;
        }
        self.events = None; // Drop the preceding job receiver, including buffered events.
        self.security_patch.clear_job_report();
        if let Err(message) = self.preflight(operation) {
            self.notice(message.clone(), ERROR);
            self.state = TaskState::Failed;
            self.operation = Some(operation);
            self.current_stage = None;
            self.image_build_complete = false;
            self.started = None;
            self.elapsed_at_finish = None;
            self.result_message = message;
            return;
        }

        let config = copy_config(&self.config);
        let expects_images = operation == Operation::Build
            || operation == Operation::Resume && resume_builds_images(Path::new(&self.config.out));
        let cancel = Arc::new(AtomicBool::new(false));
        let worker_cancel = Arc::clone(&cancel);
        let (sender, receiver) = mpsc::channel();
        let failure_sender = sender.clone();
        let wake = ctx.clone();
        let worker = std::thread::Builder::new()
            .name("hyperos-port-engine".into())
            .spawn(move || {
                let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    engine::run(config, operation.action(), sender, worker_cancel);
                }));
                if let Err(payload) = outcome {
                    let detail = payload
                        .downcast_ref::<String>()
                        .map(String::as_str)
                        .or_else(|| payload.downcast_ref::<&str>().copied())
                        .unwrap_or("未知线程异常");
                    let message = format!("任务线程异常：{detail}。请查看完整日志后继续构建。");
                    let _ = failure_sender.send(Event::Finished {
                        success: false,
                        message,
                    });
                }
                wake.request_repaint();
            });

        match worker {
            Ok(worker) => {
                self.worker = Some(worker);
                self.events = Some(receiver);
                self.cancel = cancel;
                self.state = TaskState::Running;
                self.operation = Some(operation);
                self.expects_images = expects_images;
                self.phase.clear();
                self.result_message.clear();
                self.started = Some(Instant::now());
                self.elapsed_at_finish = None;
                self.received_finished = false;
                self.current_stage = None;
                self.logs.clear();
                self.log_bytes = 0;
                self.log_sequence = 0;
                self.log_source = Path::new(&self.config.out).join("terminal.log");
                self.log_search.clear();
                self.log_filter = LogFilter::All;
                self.follow_logs = true;
                self.logs_open = true;
                self.notice = None;
                self.space = None;
                if expects_images {
                    self.reached = [false; 6];
                    self.image_build_complete = false;
                    self.artifacts.clear();
                    self.artifact_output = self.config.out.clone();
                }
            }
            Err(error) => {
                self.state = TaskState::Failed;
                self.operation = Some(operation);
                self.result_message = format!("无法启动任务线程：{error}");
            }
        }
        ctx.request_repaint();
    }

    fn request_cancel(&mut self) {
        if self.state.active() {
            self.cancel.store(true, Ordering::Release);
            self.state = TaskState::Cancelling;
        }
    }

    /// Drain only a bounded batch so a burst of logs cannot starve window events.
    fn poll_engine(&mut self, ctx: &egui::Context) {
        let mut disconnected = false;
        let mut batch_full = false;
        if let Some(receiver) = self.events.take() {
            let mut batch = Vec::with_capacity(EVENT_BATCH);
            for _ in 0..EVENT_BATCH {
                match receiver.try_recv() {
                    Ok(event) => batch.push(event),
                    Err(mpsc::TryRecvError::Empty) => break,
                    Err(mpsc::TryRecvError::Disconnected) => {
                        disconnected = true;
                        break;
                    }
                }
            }
            batch_full = batch.len() == EVENT_BATCH;
            for event in batch {
                self.apply_event(event);
            }
            if !disconnected {
                self.events = Some(receiver);
            }
        }

        if self.worker.as_ref().is_some_and(JoinHandle::is_finished) {
            if let Some(worker) = self.worker.take() {
                let _ = worker.join();
            }
        }
        if disconnected && !self.received_finished && self.state.active() {
            self.state = TaskState::Failed;
            self.elapsed_at_finish = self.started.map(|start| start.elapsed());
            self.result_message = "任务线程已退出，未收到结束结果。请查看完整日志后继续构建。".into();
            self.refresh_resume();
        }
        if batch_full {
            ctx.request_repaint();
        }
    }

    fn apply_event(&mut self, event: Event) {
        match event {
            Event::SecurityPatch(value) => self.security_patch.apply_report(&value),
            Event::Log(message) => self.push_log(&message),
            Event::Phase(phase) => {
                if self.expects_images {
                    self.current_stage = phase_stage(&phase);
                    if let Some(index) = self.current_stage {
                        self.reached[index] = true;
                    }
                }
                self.phase = phase;
            }
            Event::Space {
                used,
                remaining,
                reclaimable,
            } => {
                self.space = Some(Space {
                    used,
                    remaining,
                    reclaimable,
                });
            }
            Event::Artifact { path, bytes } => {
                if let Some(artifact) = self
                    .artifacts
                    .iter_mut()
                    .find(|artifact| artifact.path == path)
                {
                    artifact.bytes = bytes;
                } else {
                    self.artifacts.push(Artifact { path, bytes });
                }
            }
            Event::Finished { success, message } => {
                self.received_finished = true;
                self.elapsed_at_finish = self.started.map(|start| start.elapsed());
                let lower = message.to_lowercase();
                self.state = if success {
                    TaskState::Succeeded
                } else if self.cancel.load(Ordering::Acquire)
                    && (lower.contains("cancel")
                        || message.contains("取消")
                        || message.contains("已停止"))
                {
                    TaskState::Cancelled
                } else {
                    TaskState::Failed
                };
                self.image_build_complete = success
                    && self.expects_images
                    && self.image_count() == IMAGES.len();
                if success && self.expects_images && !self.image_build_complete {
                    self.state = TaskState::Failed;
                    self.result_message = format!("引擎返回成功，但只收到 {} / 5 个非空镜像产物，构建交付尚未完成。{message}", self.image_count());
                } else {
                    self.result_message = message;
                }
                self.refresh_resume();
            }
        }
    }

    fn push_log(&mut self, message: &str) {
        for line in message.lines() {
            self.log_sequence += 1;
            let mut text = strip_terminal_controls(line);
            if let Some((end, _)) = text.char_indices().nth(LOG_LINE_LIMIT) {
                text.truncate(end);
                text.push_str(" …（完整内容见导出日志）");
            }
            let search = text.to_lowercase();
            let level = classify_log(&search);
            let row_bytes = text.len() + search.len();
            while self.logs.len() >= LOG_LIMIT || self.log_bytes + row_bytes > LOG_BYTE_LIMIT {
                if let Some(old) = self.logs.pop_front() {
                    self.log_bytes = self.log_bytes.saturating_sub(old.text.len() + old.search.len());
                } else {
                    break;
                }
            }
            self.log_bytes += row_bytes;
            self.logs.push_back(LogLine {
                sequence: self.log_sequence,
                text,
                search,
                level,
            });
        }
    }

    fn poll_ui(&mut self, ctx: &egui::Context) {
        let pending: Vec<_> = self.ui_events.try_iter().take(32).collect();
        for event in pending {
            self.dialog_busy = false;
            match event {
                UiEvent::DirectoryPicked(field, path) => {
                    if let Some(path) = path {
                        let value = path.to_string_lossy().into_owned();
                        match field {
                            DirectoryField::Base => {
                                self.security_patch.clear_job_report();
                                self.config.base = value;
                                self.space = None;
                            }
                            DirectoryField::Donor => {
                                self.security_patch.clear_job_report();
                                self.config.donor = value;
                                self.space = None;
                            }
                            DirectoryField::Output => {
                                self.security_patch.clear_job_report();
                                self.config.out = value;
                                self.space = None;
                                self.refresh_resume();
                                if self.state == TaskState::Idle {
                                    self.log_source = Path::new(&self.config.out).join("terminal.log");
                                }
                            }
                            DirectoryField::Cache => {
                                self.config.cache = value;
                                self.space = None;
                            }
                        }
                    }
                }
                UiEvent::LogExported(result, was_running) => match result {
                    Ok(Some(path)) => {
                        let suffix = if was_running {
                            "；运行中的后续日志仍会写入原文件"
                        } else {
                            ""
                        };
                        self.notice(format!("完整日志已导出：{}{suffix}", path.display()), GOOD);
                    }
                    Ok(None) => {}
                    Err(message) => self.notice(message, ERROR),
                },
                UiEvent::BackgroundLoaded { request, preset, dark, reset_crop, result } => {
                    if request != self.background_request { continue; }
                    self.background_busy = false;
                    match result {
                        Ok(Some(background)) => {
                            if preset != self.appearance.preset || preset != self.active_preset || dark != self.active_dark { continue; }
                            if let Err(error) = self.materials.set_background(ctx, &background.image, self.motion) {
                                self.notice(error, ERROR);
                            } else {
                                if let Some(mut video) = self.video.take() { video.close(); }
                                let path = background.path.to_string_lossy().into_owned();
                                let scene = self.appearance.scene_mut(dark);
                                scene.path = Some(path.clone());
                                if reset_crop { scene.crop = visuals::Crop::default(); }
                                self.active_background = Some(path);
                                self.background_label = background.label;
                                self.video = background.video;
                                self.video_error_shown = false;
                                self.save_appearance();
                                self.notice("壁纸已应用", ACCENT);
                            }
                        }
                        Ok(None) => {}
                        Err(message) => self.notice(message, ERROR),
                    }
                }
            }
        }
        if self
            .notice
            .as_ref()
            .is_some_and(|notice| Instant::now() >= notice.until)
        {
            self.notice = None;
        }
    }

    fn pick_directory(&mut self, field: DirectoryField) {
        if self.dialog_busy || self.busy() {
            return;
        }
        let current = match field {
            DirectoryField::Base => &self.config.base,
            DirectoryField::Donor => &self.config.donor,
            DirectoryField::Output => &self.config.out,
            DirectoryField::Cache => &self.config.cache,
        };
        let initial = existing_parent(Path::new(current));
        let sender = self.ui_sender.clone();
        self.dialog_busy = true;
        let result = std::thread::Builder::new()
            .name("hyperos-folder-dialog".into())
            .spawn(move || {
                let mut dialog = rfd::FileDialog::new().set_title(field.dialog_title());
                if let Some(initial) = initial {
                    dialog = dialog.set_directory(initial);
                }
                let path = dialog.pick_folder();
                let _ = sender.send(UiEvent::DirectoryPicked(field, path));
            });
        if let Err(error) = result {
            self.dialog_busy = false;
            self.notice(format!("无法打开目录选择窗口：{error}"), ERROR);
        }
    }

    fn save_appearance(&mut self) {
        self.appearance.glass = self.soft_effects;
        self.appearance.motion = self.motion;
        self.appearance.background = None;
        self.appearance_save_at = None;
        if let Err(error) = self.appearance.save() { self.notice(error, WARNING); }
    }

    fn load_background(&mut self, path: PathBuf, ctx: egui::Context, reset_crop: bool) {
        let sender = self.ui_sender.clone();
        self.background_request += 1;
        let request = self.background_request;
        let dark = self.active_dark;
        let preset = self.active_preset;
        self.background_busy = true;
        if let Err(error) = std::thread::Builder::new().name("hyperos-background-decode".into()).spawn(move || {
            let result = read_wallpaper(path).map(Some);
            let _ = sender.send(UiEvent::BackgroundLoaded { request, preset, dark, reset_crop, result });
            ctx.request_repaint();
        }) {
            self.background_busy = false;
            self.notice(format!("无法读取背景：{error}"), ERROR);
        }
    }

    fn pick_background(&mut self, ctx: &egui::Context) {
        if self.background_busy || self.dialog_busy { return; }
        let initial = self.appearance.scene(self.active_dark).path.as_ref().and_then(|path| existing_parent(Path::new(path)));
        let sender = self.ui_sender.clone();
        let ctx = ctx.clone();
        self.background_busy = true;
        self.background_request += 1;
        let request = self.background_request;
        let dark = self.active_dark;
        let preset = self.active_preset;
        if let Err(error) = std::thread::Builder::new().name("hyperos-background-dialog".into()).spawn(move || {
            let mut dialog = rfd::FileDialog::new()
                .set_title("选择全景壁纸")
                .add_filter("图片、视频与壁纸包", &["png", "jpg", "jpeg", "mp4", "m4v", "mov", "webm", "wmv", "avi", "mpkg"])
                .add_filter("图片", &["png", "jpg", "jpeg"])
                .add_filter("视频", &["mp4", "m4v", "mov", "webm", "wmv", "avi"])
                .add_filter("Wallpaper Engine 包", &["mpkg"]);
            if let Some(initial) = initial { dialog = dialog.set_directory(initial); }
            let result = dialog.pick_file().map(read_wallpaper).transpose();
            let _ = sender.send(UiEvent::BackgroundLoaded { request, preset, dark, reset_crop: true, result });
            ctx.request_repaint();
        }) {
            self.background_busy = false;
            self.notice(format!("无法打开背景选择窗口：{error}"), ERROR);
        }
    }

    fn restore_background(&mut self, ctx: &egui::Context) {
        if self.background_busy { return; }
        if let Err(error) = self.materials.restore_default(ctx, self.active_preset, self.active_dark, self.motion) { self.notice(error, ERROR); return; }
        if let Some(mut video) = self.video.take() { video.close(); }
        *self.appearance.scene_mut(self.active_dark) = visuals::SceneSettings::default();
        self.active_background = None;
        self.background_label = self.active_preset.backdrop_label(self.active_dark);
        self.save_appearance();
        self.notice("已恢复内置背景", ACCENT);
    }

    fn reset_theme_defaults(&mut self, ctx: &egui::Context, preset: visuals::ThemePreset) {
        let active = self.appearance.reset_preset(preset);
        let result = if active {
            // Invalidate pending decodes and file dialogs before replacing the scene.
            self.background_request += 1;
            self.background_busy = false;
            if let Some(mut video) = self.video.take() { video.close(); }
            if self.active_preset != preset {
                visuals::set_preset(ctx, preset);
                configure_style(ctx);
            }
            ctx.set_theme(self.appearance.theme.preference());
            self.active_preset = preset;
            self.active_dark = ctx.theme() == egui::Theme::Dark;
            self.active_background = None;
            self.background_label = preset.backdrop_label(self.active_dark);
            self.video_error_shown = false;
            self.materials.restore_default(ctx, preset, self.active_dark, self.motion)
        } else { Ok(()) };
        match result {
            Ok(()) => self.notice(format!("已恢复{}主题默认", preset.label()), ACCENT),
            Err(error) => self.notice(error, ERROR),
        }
        self.save_appearance();
        ctx.request_repaint();
    }

    fn appearance_changed(&mut self) {
        self.appearance.glass = self.soft_effects;
        self.appearance.motion = self.motion;
        self.appearance_save_at = Some(Instant::now() + Duration::from_millis(350));
    }

    fn sync_appearance(&mut self, ctx: &egui::Context) {
        let preset_changed = self.appearance.preset != self.active_preset;
        if preset_changed {
            visuals::set_preset(ctx, self.appearance.preset);
            configure_style(ctx);
        }
        ctx.set_theme(self.appearance.theme.preference());
        let dark = ctx.theme() == egui::Theme::Dark;
        if preset_changed || dark != self.active_dark {
            self.active_preset = self.appearance.preset;
            self.active_dark = dark;
            self.background_request += 1;
            self.background_busy = false;
            if let Some(mut video) = self.video.take() { video.close(); }
            self.active_background = None;
            self.background_label = self.active_preset.backdrop_label(dark);
            if let Err(error) = self.materials.restore_default(ctx, self.active_preset, dark, self.motion) { self.notice(error, ERROR); }
            if let Some(path) = self.appearance.scene(dark).path.as_ref().map(PathBuf::from) { self.load_background(path, ctx.clone(), false); }
        }
        if self.appearance_save_at.is_some_and(|when| Instant::now() >= when) { self.save_appearance(); }
    }

    fn poll_video(&mut self, ctx: &egui::Context) {
        let hidden = ctx.input(|input| input.viewport().minimized.unwrap_or(false));
        let paused = self.appearance.video_paused || !self.motion || hidden;
        let mut error = None;
        if let Some(video) = &mut self.video {
            let status = video.status();
            if status.paused != paused { video.set_paused(paused); }
            if !self.video_error_shown && status.error.is_some() { error = status.error; self.video_error_shown = true; }
            let interval = Duration::from_secs_f32(1.0 / self.appearance.video_fps as f32);
            if !paused && self.video_last_upload.elapsed() >= interval {
                if let Some(image) = video.poll_latest() {
                    if let Err(message) = self.materials.update_frame(&image) { error = Some(message); video.set_paused(true); self.appearance.video_paused = true; }
                    self.video_last_upload = Instant::now();
                }
            }
            if !paused { ctx.request_repaint_after(interval); }
        }
        if let Some(error) = error { self.notice(error, ERROR); }
    }

    fn export_log(&mut self) {
        if self.dialog_busy {
            return;
        }
        let source = self.log_source.clone();
        if !source.is_file() {
            self.notice("完整日志尚未创建。可以先复制当前显示的日志。", WARNING);
            return;
        }
        let sender = self.ui_sender.clone();
        let was_running = self.busy();
        self.dialog_busy = true;
        let result = std::thread::Builder::new()
            .name("hyperos-log-export".into())
            .spawn(move || {
                let destination = rfd::FileDialog::new()
                    .set_title("导出完整运行日志")
                    .set_file_name("OnePlus13-HyperOS4.log")
                    .add_filter("日志", &["log", "txt"])
                    .save_file();
                let result = if let Some(destination) = destination {
                    if same_existing_path(&source, &destination) {
                        Err("导出位置与当前日志相同，请选择另一个文件名。".into())
                    } else {
                        std::fs::copy(&source, &destination)
                            .map(|_| Some(destination))
                            .map_err(|error| format!("导出日志失败：{error}"))
                    }
                } else {
                    Ok(None)
                };
                let _ = sender.send(UiEvent::LogExported(result, was_running));
            });
        if let Err(error) = result {
            self.dialog_busy = false;
            self.notice(format!("无法打开日志导出窗口：{error}"), ERROR);
        }
    }

    fn image(&self, name: &str) -> Option<&Artifact> {
        self.artifacts.iter().find(|artifact| {
            artifact.bytes > 0
                && Path::new(&artifact.path)
                    .file_name()
                    .is_some_and(|file| file.to_string_lossy().eq_ignore_ascii_case(name))
        })
    }

    fn image_count(&self) -> usize {
        IMAGES.iter().filter(|name| self.image(name).is_some()).count()
    }

    fn elapsed(&self) -> Duration {
        self.elapsed_at_finish
            .or_else(|| self.started.map(|start| start.elapsed()))
            .unwrap_or_default()
    }

    fn state_label(&self) -> &'static str {
        match self.state {
            TaskState::Idle => "就绪",
            TaskState::Running => "运行中",
            TaskState::Cancelling => "正在停止",
            TaskState::Succeeded if self.image_build_complete => "构建完成",
            TaskState::Succeeded => "操作完成",
            TaskState::Failed => "需要处理",
            TaskState::Cancelled => "已取消",
        }
    }

    fn operation_label(&self) -> &'static str {
        match self.operation {
            Some(Operation::Resume) if !self.expects_images => "继续诊断",
            Some(Operation::Resume) => Operation::Resume.label(),
            Some(operation) => operation.label(),
            None => "本次任务",
        }
    }
}

#[path = "gui_layout.rs"]
mod presentation;

fn copy_config(config: &Config) -> Config {
    Config {
        base: config.base.clone(),
        donor: config.donor.clone(),
        out: config.out.clone(),
        cache: config.cache.clone(),
        memory_mb: config.memory_mb,
        cpus: config.cpus,
        keep_work: config.keep_work,
        accelerator: config.accelerator.clone(),
        security_patch_date: config.security_patch_date.clone(),
    }
}

fn font_definitions() -> egui::FontDefinitions {
    let mut fonts = egui::FontDefinitions::default();
    let embedded = include_bytes!("../assets/chinese.ttf");
    let recognized = embedded.starts_with(b"\0\x01\0\0")
        || embedded.starts_with(b"OTTO")
        || embedded.starts_with(b"ttcf");
    let font = if recognized {
        Some(egui::FontData::from_static(embedded))
    } else {
        [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyh.ttf"]
            .iter()
            .find_map(|path| std::fs::read(path).ok())
            .map(egui::FontData::from_owned)
    };
    if let Some(font) = font {
        fonts.font_data.insert("local-chinese".into(), font.into());
        for family in [FontFamily::Proportional, FontFamily::Monospace] {
            fonts.families.entry(family).or_default().push("local-chinese".into());
        }
    }
    fonts.font_data.insert("phosphor".into(), egui::FontData::from_static(include_bytes!("../assets/phosphor-regular.ttf")).into());
    fonts.families.insert(FontFamily::Name("phosphor".into()), vec!["phosphor".into()]);
    fonts
}

fn configure_fonts(ctx: &egui::Context) {
    ctx.set_fonts(font_definitions());
}

fn configure_style(ctx: &egui::Context) {
    for theme in [egui::Theme::Light, egui::Theme::Dark] {
        let dark = theme == egui::Theme::Dark;
        let p = visuals::Palette::for_preset(visuals::selected_preset(ctx), dark);
        let mut style = egui::Style::default();
        style.visuals = theme.default_visuals();
        style.visuals.override_text_color = Some(p.text);
        style.visuals.weak_text_color = Some(p.muted);
        style.visuals.panel_fill = p.background;
        style.visuals.window_fill = p.card;
        style.visuals.extreme_bg_color = p.field;
        style.visuals.faint_bg_color = p.weak;
        style.visuals.hyperlink_color = p.accent;
        style.visuals.code_bg_color = p.field;
        style.visuals.text_edit_bg_color = Some(p.field);
        style.visuals.warn_fg_color = p.warning;
        style.visuals.error_fg_color = p.error;
        style.visuals.window_stroke = Stroke::new(1.0, p.border);
        style.visuals.selection.bg_fill = p.active;
        style.visuals.selection.stroke = Stroke::new(1.0_f32, p.text);
        style.visuals.window_corner_radius = CornerRadius::same(20);
        style.visuals.widgets.noninteractive.bg_fill = p.card;
        style.visuals.widgets.noninteractive.weak_bg_fill = p.weak;
        style.visuals.widgets.noninteractive.bg_stroke = Stroke::new(0.8, p.border.gamma_multiply(0.85));
        style.visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0, p.text);
        style.visuals.widgets.inactive.bg_fill = p.field;
        style.visuals.widgets.inactive.weak_bg_fill = p.weak;
        style.visuals.widgets.inactive.bg_stroke = Stroke::new(0.85_f32, p.border.gamma_multiply(0.85));
        style.visuals.widgets.inactive.fg_stroke = Stroke::new(1.0_f32, p.secondary);
        style.visuals.widgets.inactive.corner_radius = CornerRadius::same(10);
        style.visuals.widgets.hovered.bg_fill = p.hover;
        style.visuals.widgets.hovered.weak_bg_fill = p.hover;
        style.visuals.widgets.hovered.bg_stroke = Stroke::new(1.0_f32, p.accent);
        style.visuals.widgets.hovered.fg_stroke = Stroke::new(1.0_f32, p.text);
        style.visuals.widgets.hovered.corner_radius = CornerRadius::same(10);
        style.visuals.widgets.active.bg_fill = p.active;
        style.visuals.widgets.active.weak_bg_fill = p.active;
        style.visuals.widgets.active.bg_stroke = Stroke::new(1.0_f32, p.accent);
        style.visuals.widgets.active.fg_stroke = Stroke::new(1.0_f32, p.text);
        style.visuals.widgets.active.corner_radius = CornerRadius::same(10);
        style.spacing.item_spacing = Vec2::new(8.0, 6.0);
        style.spacing.button_padding = Vec2::new(11.0, 6.0);
        style.spacing.interact_size = Vec2::new(28.0, 28.0);
        style.spacing.window_margin = Margin::same(16);
        style.spacing.scroll.floating = true;
        style.spacing.scroll.bar_width = 5.0;
        style.spacing.scroll.floating_width = 5.0;
        style.spacing.scroll.foreground_color = false;
        style.animation_time = 0.16;
        style.text_styles.insert(TextStyle::Heading, FontId::proportional(22.0));
        style.text_styles.insert(TextStyle::Body, FontId::proportional(13.0));
        style.text_styles.insert(TextStyle::Button, FontId::proportional(13.0));
        style.text_styles.insert(TextStyle::Small, FontId::proportional(11.0));
        style.text_styles.insert(TextStyle::Monospace, FontId::monospace(12.0));
        ctx.set_style_of(theme, style);
    }
}

fn card(soft_effects: bool) -> visuals::Pane {
    visuals::Pane::new(soft_effects)
}

fn icon_text(glyph: char, size: f32, color: Color32) -> RichText {
    RichText::new(glyph.to_string()).font(FontId::new(size, FontFamily::Name("phosphor".into()))).color(color)
}

fn subtle_divider(ui: &mut Ui) {
    let border = visuals::palette(ui).border;
    let (rect, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 1.0), Sense::hover());
    ui.painter().line_segment([rect.left_center(), rect.right_center()], Stroke::new(0.7, border.gamma_multiply(0.55)));
}

/// Semantic Material 3 status badge with tonal container fill, hairline stroke, and leading indicator dot.
fn status_badge(ui: &mut Ui, text: &str, tone: Color32, neutral: bool) {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let fill = if neutral { p.pill_fill(dark, glass) } else { p.tonal_fill(tone, dark, glass) };
    let stroke_color = if neutral { p.border.gamma_multiply(0.6) } else { p.tonal_stroke(tone, dark) };
    let font = FontId::proportional(11.0);
    let galley = ui.painter().layout_no_wrap(text.to_owned(), font.clone(), tone);
    let width = (galley.size().x + 28.0).ceil().max(52.0);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 23.0), Sense::hover());
    ui.painter().rect(rect, 11.5, fill, Stroke::new(0.75, stroke_color), egui::StrokeKind::Inside);
    let dot_center = egui::pos2(rect.left() + 10.5, rect.center().y);
    ui.painter().circle_filled(dot_center, 2.5, tone);
    ui.painter().text(egui::pos2(rect.left() + 17.5, rect.center().y), egui::Align2::LEFT_CENTER, text, font, tone);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, text));
}

fn tonal_chip(ui: &mut Ui, text: &str) {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let font = FontId::proportional(10.5);
    let galley = ui.painter().layout_no_wrap(text.to_owned(), font.clone(), p.muted);
    let width = (galley.size().x + 16.0).ceil().max(38.0);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 21.0), Sense::hover());
    ui.painter().rect(
        rect,
        10.5,
        p.pill_fill(dark, glass),
        Stroke::new(0.65, p.border.gamma_multiply(0.55)),
        egui::StrokeKind::Inside,
    );
    ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, text, font, p.muted);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, text));
}

fn accent_summary_chip(ui: &mut Ui, text: &str) {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let font = FontId::monospace(11.0);
    let galley = ui.painter().layout_no_wrap(text.to_owned(), font.clone(), p.accent);
    let width = (galley.size().x + 18.0).ceil().max(56.0);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 22.0), Sense::hover());
    ui.painter().rect(
        rect,
        11.0,
        p.tonal_fill(p.accent, dark, glass),
        Stroke::new(0.75, p.tonal_stroke(p.accent, dark)),
        egui::StrokeKind::Inside,
    );
    ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, text, font, p.accent);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, text));
}

fn header_icon_button(ui: &mut Ui, icon: char, tooltip: &str) -> egui::Response {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(34.0, 30.0), Sense::click());
    let hover = ui.ctx().animate_bool_with_time(response.id.with("hover"), response.hovered(), ui.style().animation_time.min(0.14));
    let base = p.pill_fill(dark, glass);
    let fill = if hover > 0.0 { visuals::mix_color(p.card, p.accent, 0.12 * hover) } else { base };
    let stroke = Stroke::new(0.8, if hover > 0.0 { visuals::mix_color(p.border, p.accent, 0.65 * hover) } else { p.border.gamma_multiply(0.68) });
    ui.painter().rect(rect, 15.0, fill, stroke, egui::StrokeKind::Inside);
    let fg = if hover > 0.0 { p.text } else { p.secondary };
    ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, icon.to_string(), FontId::new(16.5, FontFamily::Name("phosphor".into())), fg);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, tooltip));
    response.on_hover_cursor(egui::CursorIcon::PointingHand).on_hover_text(tooltip)
}

fn header_pill(ui: &mut Ui, dot: Option<Color32>, icon: Option<char>, text: &str) -> egui::Response {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let galley = ui.painter().layout_no_wrap(text.to_owned(), FontId::proportional(11.5), p.text);
    let lead = if dot.is_some() { 13.0 } else if icon.is_some() { 15.0 } else { 0.0 };
    let width = (galley.size().x + lead + 22.0).max(54.0);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 30.0), Sense::click());
    let hover = ui.ctx().animate_bool_with_time(response.id.with("hover"), response.hovered(), ui.style().animation_time.min(0.14));
    let base = p.pill_fill(dark, glass);
    let fill = if hover > 0.0 { visuals::mix_color(p.card, p.accent, 0.12 * hover) } else { base };
    let stroke = Stroke::new(0.8, if hover > 0.0 { visuals::mix_color(p.border, p.accent, 0.65 * hover) } else { p.border.gamma_multiply(0.68) });
    ui.painter().rect(rect, 15.0, fill, stroke, egui::StrokeKind::Inside);
    let mut cursor_x = rect.left() + 11.0;
    if let Some(dot_color) = dot {
        ui.painter().circle_filled(egui::pos2(cursor_x + 3.5, rect.center().y), 3.4, dot_color);
        cursor_x += 12.0;
    } else if let Some(glyph) = icon {
        ui.painter().text(egui::pos2(cursor_x + 5.0, rect.center().y), egui::Align2::CENTER_CENTER, glyph.to_string(), FontId::new(13.5, FontFamily::Name("phosphor".into())), p.secondary);
        cursor_x += 14.0;
    }
    let fg = if hover > 0.0 { p.text } else { p.secondary };
    ui.painter().text(egui::pos2(cursor_x, rect.center().y), egui::Align2::LEFT_CENTER, text, FontId::proportional(11.5), fg);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, text));
    response.on_hover_cursor(egui::CursorIcon::PointingHand)
}

/// Displays the current active light/dark mode state (`[☾ 深色]` or `[☀ 浅色]`) so it
/// stays semantically consistent with the adjacent `[● 主题]` status pill; clicking swaps mode.
fn header_mode_pill(ui: &mut Ui, active_dark: bool) -> egui::Response {
    let p = visuals::palette(ui);
    let glass = visuals::glass_enabled(ui);
    let label = if active_dark { "深色" } else { "浅色" };
    let galley = ui.painter().layout_no_wrap(label.to_owned(), FontId::proportional(11.5), p.text);
    let width = (galley.size().x + 36.0).max(64.0);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 30.0), Sense::click());
    let hover = ui.ctx().animate_bool_with_time(response.id.with("hover"), response.hovered(), ui.style().animation_time.min(0.14));
    let base_solid = if hover > 0.0 { visuals::mix_color(p.card, p.accent, 0.12 * hover) } else { p.weak };
    let fill = if hover > 0.0 { base_solid } else { p.pill_fill(active_dark, glass) };
    let stroke = Stroke::new(0.8, if hover > 0.0 { visuals::mix_color(p.border, p.accent, 0.65 * hover) } else { p.border.gamma_multiply(0.68) });
    ui.painter().rect(rect, 15.0, fill, stroke, egui::StrokeKind::Inside);
    let glyph_fg = if hover > 0.0 { p.accent } else { p.secondary };
    visuals::paint_mode_glyph(ui.painter(), egui::pos2(rect.left() + 14.5, rect.center().y), active_dark, glyph_fg);
    let fg = if hover > 0.0 { p.text } else { p.secondary };
    ui.painter().text(egui::pos2(rect.left() + 25.0, rect.center().y), egui::Align2::LEFT_CENTER, label, FontId::proportional(11.5), fg);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, format!("当前{}模式，点击切换明暗", label)));
    response.on_hover_cursor(egui::CursorIcon::PointingHand)
}

// 24pt pill, 6pt frame padding, plus room for the stroke and pixel rounding.
const SEGMENTED_ROW_HEIGHT: f32 = 34.0;

/// Material 3 Segmented Capsule Control for mutually exclusive mode/tab choices.
fn segmented_pills<T: Copy + PartialEq>(ui: &mut Ui, id_salt: impl egui::AsIdSalt, items: &[(T, &str)], current: &mut T) -> bool {
    let mut changed = false;
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    ui.push_id(id_salt, |ui| {
        egui::Frame::new()
            .fill(p.pill_fill(dark, glass))
            .stroke(Stroke::new(0.75, p.border.gamma_multiply(0.6)))
            .corner_radius(100)
            .inner_margin(Margin::symmetric(3, 3))
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing.x = 3.0;
                ui.horizontal(|ui| {
                    for (index, (val, label)) in items.iter().copied().enumerate() {
                        let selected = *current == val;
                        let galley = ui.painter().layout_no_wrap(label.to_owned(), FontId::proportional(11.5), p.text);
                        let (rect, response) = ui.allocate_exact_size(Vec2::new(galley.size().x + 22.0, 24.0), Sense::click());
                        let hover = ui.ctx().animate_bool_with_time(response.id.with(("seg-hover", index)), response.hovered() && !selected, ui.style().animation_time.min(0.14));
                        if selected {
                            let active_fill = visuals::mix_color(p.card, p.accent, if dark { 0.20 } else { 0.12 });
                            let active_stroke = Stroke::new(0.85, p.tonal_stroke(p.accent, dark));
                            ui.painter().rect(rect, 12.0, active_fill, active_stroke, egui::StrokeKind::Inside);
                        } else if hover > 0.0 {
                            ui.painter().rect_filled(rect, 12.0, Color32::from_rgba_unmultiplied(p.hover.r(), p.hover.g(), p.hover.b(), (140.0 * hover) as u8));
                        }
                        let fg = if selected { p.text } else if hover > 0.0 { p.text } else { p.secondary };
                        let font = FontId::proportional(11.5);
                        ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, label, font, fg);
                        response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, true, selected, label));
                        if response.on_hover_cursor(egui::CursorIcon::PointingHand).clicked() && !selected {
                            *current = val;
                            changed = true;
                        }
                    }
                });
            });
    });
    changed
}

fn selectable_chip(ui: &mut Ui, label: &str, active: bool) -> egui::Response {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let fill = if active { p.tonal_fill(p.accent, dark, false) } else { p.weak };
    let stroke = if active { Stroke::new(0.9, p.tonal_stroke(p.accent, dark)) } else { Stroke::new(0.7, p.border.gamma_multiply(0.65)) };
    let fg = if active { p.accent } else { p.secondary };
    ui.add(
        egui::Button::new(RichText::new(label).size(11.5).strong().color(fg))
            .corner_radius(100)
            .fill(fill)
            .stroke(stroke)
            .min_size(Vec2::new(48.0, 25.0)),
    )
    .on_hover_cursor(egui::CursorIcon::PointingHand)
}

struct PillChipButton<'a> {
    text: &'a str,
    accent: bool,
}

impl egui::Widget for PillChipButton<'_> {
    fn ui(self, ui: &mut Ui) -> egui::Response {
        let p = visuals::palette(ui);
        let dark = ui.visuals().dark_mode;
        let glass = visuals::glass_enabled(ui);
        let enabled = ui.is_enabled();
        let font_size = if self.accent { 11.5 } else { 11.0 };
        let font = FontId::proportional(font_size);
        let galley = ui.painter().layout_no_wrap(self.text.to_owned(), font.clone(), p.text);
        let height = if self.accent { 25.0 } else { 23.0 };
        let h_pad = if self.accent { 22.0 } else { 18.0 };
        let width = (galley.size().x + h_pad).ceil().max(if self.accent { 58.0 } else { 44.0 });
        let (rect, response) = ui.allocate_exact_size(Vec2::new(width, height), Sense::click());
        let hover = ui.ctx().animate_bool_with_time(
            response.id.with("pill-hover"),
            enabled && response.hovered(),
            ui.style().animation_time.min(0.14),
        );
        let pressed = enabled && response.is_pointer_button_down_on();
        let fill = if !enabled {
            p.pill_fill(dark, glass).gamma_multiply(0.55)
        } else if self.accent {
            let base = p.tonal_fill(p.accent, dark, false);
            if pressed {
                visuals::mix_color(base, p.accent, 0.22)
            } else if hover > 0.0 {
                visuals::mix_color(base, p.accent, 0.12 * hover)
            } else {
                base
            }
        } else if pressed {
            visuals::mix_color(p.card, p.accent, 0.18)
        } else if hover > 0.0 {
            visuals::mix_color(p.card, p.accent, 0.10 * hover)
        } else {
            p.pill_fill(dark, glass)
        };
        let stroke = if !enabled {
            Stroke::new(0.65, p.border.gamma_multiply(0.38))
        } else if self.accent {
            Stroke::new(0.85, p.tonal_stroke(p.accent, dark))
        } else if hover > 0.0 {
            Stroke::new(0.8, visuals::mix_color(p.border, p.accent, 0.65 * hover))
        } else {
            Stroke::new(0.75, p.border.gamma_multiply(0.65))
        };
        let fg = if !enabled {
            p.muted.gamma_multiply(0.75)
        } else if self.accent {
            p.accent
        } else if hover > 0.0 {
            p.text
        } else {
            p.secondary
        };
        ui.painter().rect(rect, height * 0.5, fill, stroke, egui::StrokeKind::Inside);
        ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, self.text, font, fg);
        response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, self.text));
        if enabled {
            response.on_hover_cursor(egui::CursorIcon::PointingHand)
        } else {
            response
        }
    }
}

fn accent_pill_widget<'a>(_ui: &Ui, text: &'a str) -> PillChipButton<'a> {
    PillChipButton { text, accent: true }
}

fn accent_pill_button(ui: &mut Ui, text: &str) -> egui::Response {
    ui.add(accent_pill_widget(ui, text))
}

fn path_field(ui: &mut Ui, title: &str, hint: &str, value: &mut String, enabled: bool) -> PathResponse {
    let p = visuals::palette(ui);
    ui.label(RichText::new(title).size(13.0).strong().color(p.text));
    ui.label(RichText::new(hint).size(10.8).color(p.muted));
    ui.add_space(3.0);
    let mut result = PathResponse { browse: false, edited: false, lost_focus: false };
    ui.add_enabled_ui(enabled, |ui| {
        let row_width = ui.available_width();
        let (row, _) = ui.allocate_exact_size(Vec2::new(row_width, 34.0), Sense::hover());
        let button_width = 38.0;
        let gap = 7.0;
        let field = egui::Rect::from_min_max(row.min, egui::pos2((row.right() - button_width - gap).max(row.left() + 24.0), row.bottom()));
        let button = egui::Rect::from_min_max(egui::pos2(row.right() - button_width, row.top()), row.max);
        {
            let mut ui = visuals::child_at(ui, field, Layout::top_down(Align::Min), (title, "path-edit"));
            let edit = ui.add_sized(
                field.size(),
                egui::TextEdit::singleline(value)
                    .desired_width(f32::INFINITY)
                    .hint_text("选择文件夹")
                    .font(FontId::proportional(12.0))
                    .margin(Vec2::new(10.0, 7.0)),
            );
            result.edited = edit.changed();
            result.lost_focus = edit.lost_focus();
            edit.on_hover_text(if value.is_empty() { "尚未选择目录" } else { value.as_str() });
        }
        let mut button_ui = visuals::child_at(ui, button, Layout::top_down(Align::Min), (title, "path-browse"));
        let background = button_ui.painter().add(egui::Shape::Noop);
        let response = button_ui.add_sized(
            button.size(),
            egui::Button::new(icon_text('\u{e256}', 17.5, p.accent)).frame(false),
        );
        let tint = if response.is_pointer_button_down_on() { p.active } else if response.hovered() { p.hover } else { p.weak };
        let border = if response.has_focus() { p.accent } else { p.border };
        let pixel = 1.0 / button_ui.ctx().pixels_per_point();
        button_ui.painter().set(background, egui::epaint::RectShape::new(
            button.shrink(0.5 * pixel), 10.0, visuals::mix_color(p.field, tint, 0.4),
            Stroke::new(pixel, border), egui::StrokeKind::Inside,
        ));
        let tooltip = format!("选择{title}文件夹");
        response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, &tooltip));
        result.browse = response
            .on_hover_cursor(egui::CursorIcon::PointingHand)
            .on_hover_text(tooltip)
            .clicked();
    });
    result
}

fn appearance_range(
    ui: &mut Ui,
    id: &str,
    title: &str,
    value: &mut f32,
    range: std::ops::RangeInclusive<f32>,
    speed: f64,
    decimals: usize,
    enabled: bool,
) -> bool {
    let mut changed = false;
    ui.scope_builder(egui::UiBuilder::new().scope_id(ui.make_persistent_id(("appearance-control", id))), |ui| {
        let p = visuals::palette(ui);
        ui.label(RichText::new(title).size(13.5).strong().color(p.text));
        ui.add_enabled_ui(enabled, |ui| {
            let (row, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 28.0), Sense::hover());
            let number_width = 72.0;
            let rail = egui::Rect::from_min_max(row.min, egui::pos2((row.right() - number_width - 12.0).max(row.left() + 40.0), row.bottom()));
            let mut rail_ui = visuals::child_at(ui, rail, Layout::left_to_right(Align::Center), "rail");
            rail_ui.spacing_mut().slider_width = rail.width();
            rail_ui.visuals_mut().widgets.inactive.bg_fill = p.border.gamma_multiply(0.65);
            rail_ui.visuals_mut().selection.bg_fill = p.accent;
            changed |= rail_ui.add(egui::Slider::new(value, range.clone()).show_value(false).trailing_fill(true).fixed_decimals(decimals)).changed();
            let number = egui::Rect::from_min_max(egui::pos2(row.right() - number_width, row.top()), row.max);
            if ui.ctx().data(|data| data.get_temp::<bool>(egui::Id::unique("op13::capture-enabled"))).unwrap_or(false) {
                ui.ctx().data_mut(|data| {
                    let key = egui::Id::unique("op13::appearance-controls");
                    let mut controls = data.get_temp::<serde_json::Value>(key).unwrap_or_else(|| serde_json::json!({}));
                    controls[id] = serde_json::json!({"rail": [rail.min.x, rail.min.y, rail.max.x, rail.max.y],
                        "number": [number.min.x, number.min.y, number.max.x, number.max.y]});
                    data.insert_temp(key, controls);
                });
            }
            let mut number_ui = visuals::child_at(ui, number, Layout::left_to_right(Align::Center), "number");
            changed |= number_ui.add_sized(number.size(), egui::DragValue::new(value).range(range).speed(speed).fixed_decimals(decimals)).changed();
        });
    });
    changed
}

fn small_button_widget<'a>(_ui: &Ui, text: &'a str) -> PillChipButton<'a> {
    PillChipButton { text, accent: false }
}

fn small_button(ui: &mut Ui, text: &str) -> egui::Response {
    ui.add(small_button_widget(ui, text))
}

fn action_button(text: &str, width: f32, primary: bool, danger: bool) -> visuals::ActionButton<'_> {
    visuals::ActionButton::new(text, width, primary, danger)
}

fn stage_tile(ui: &mut Ui, index: usize, state: &str, color: Color32, active: bool, completed: bool, width: f32) {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 32.0), Sense::hover());
    let amount = ui.ctx().animate_bool_with_time(egui::Id::unique(("stage-active", index)), active, ui.style().animation_time);
    let hover = ui.ctx().animate_bool_with_time(response.id.with("stage-hover"), response.hovered(), ui.style().animation_time.min(0.14));
    let base_alpha = if dark { 42 } else { 78 };
    let rest_fill = if glass {
        Color32::from_rgba_unmultiplied(p.weak.r(), p.weak.g(), p.weak.b(), base_alpha + (hover * 28.0) as u8)
    } else {
        visuals::mix_color(p.card, p.weak, 0.55 + hover * 0.25)
    };
    ui.painter().rect(rect, 9.0, rest_fill, Stroke::new(0.65, p.border.gamma_multiply(if active || completed { 0.68 } else { 0.36 })), egui::StrokeKind::Inside);
    if amount > 0.0 {
        ui.painter().rect(
            rect,
            9.0,
            Color32::from_rgba_unmultiplied(p.accent.r(), p.accent.g(), p.accent.b(), (28.0 * amount) as u8),
            Stroke::new(0.85, p.accent.gamma_multiply(0.55 * amount)),
            egui::StrokeKind::Inside,
        );
    } else if completed {
        ui.painter().rect_filled(rect, 9.0, Color32::from_rgba_unmultiplied(p.good.r(), p.good.g(), p.good.b(), if dark { 20 } else { 16 }));
    }
    let center = egui::pos2(rect.left() + 14.0, rect.center().y);
    let circle = if completed { p.good } else { p.accent };
    let fill = Color32::from_rgba_unmultiplied(circle.r(), circle.g(), circle.b(), if active { 68 } else if completed { 54 } else { 38 });
    ui.painter().circle_filled(center, 9.5, fill);
    if completed {
        ui.painter().line_segment([center + egui::vec2(-3.4, 0.0), center + egui::vec2(-0.8, 2.5)], Stroke::new(1.25, p.good));
        ui.painter().line_segment([center + egui::vec2(-0.8, 2.5), center + egui::vec2(3.9, -2.9)], Stroke::new(1.25, p.good));
    } else {
        ui.painter().text(center, egui::Align2::CENTER_CENTER, (index + 1).to_string(), FontId::monospace(9.5), color);
    }
    let title_rect = egui::Rect::from_min_size(egui::pos2(rect.left() + 30.0, rect.top() + 3.0), Vec2::new((width - 34.0).max(28.0), 16.0));
    let mut title = visuals::child_at(ui, title_rect, Layout::top_down(Align::Min), ("stage-label", index));
    title.add(egui::Label::new(RichText::new(STAGES[index]).size(11.0).color(if active || completed { p.text } else { p.secondary })).truncate());
    ui.painter().text(egui::pos2(rect.left() + 30.0, rect.bottom() - 4.5), egui::Align2::LEFT_BOTTOM, state, FontId::proportional(9.0), color);
}

fn artifact_tile(ui: &mut Ui, name: &str, artifact: Option<&Artifact>, width: f32) -> egui::Response {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let confirmed = artifact.is_some();
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 24.0), if confirmed { Sense::click() } else { Sense::hover() });
    let hover = ui.ctx().animate_bool_with_time(response.id.with("artifact-hover"), response.hovered() && confirmed, ui.style().animation_time.min(0.14));
    let fill = if confirmed { p.tonal_fill(p.good, dark, glass) } else { p.pill_fill(dark, glass) };
    let border = if confirmed {
        Stroke::new(0.85, p.tonal_stroke(p.good, dark).gamma_multiply(0.8 + hover * 0.2))
    } else {
        Stroke::new(0.65, p.border.gamma_multiply(0.48))
    };
    ui.painter().rect(rect, 8.0, fill, border, egui::StrokeKind::Inside);
    ui.painter().circle_filled(egui::pos2(rect.left() + 8.5, rect.center().y), 2.6, if confirmed { p.good } else { p.muted.gamma_multiply(0.55) });
    let label = egui::Rect::from_min_max(egui::pos2(rect.left() + 16.5, rect.top() + 4.0), egui::pos2(rect.right() - 4.0, rect.bottom()));
    let mut title = visuals::child_at(ui, label, Layout::top_down(Align::Min), ("image-label", name));
    title.add(egui::Label::new(RichText::new(name).monospace().size(10.0).color(if confirmed { p.text } else { p.secondary })).truncate());
    let response = if confirmed { response.on_hover_cursor(egui::CursorIcon::PointingHand) } else { response };
    if let Some(artifact) = artifact { response.on_hover_text(format!("{}\n{} · 点击复制镜像路径", artifact.path, format_bytes(artifact.bytes))) }
    else { response.on_hover_text(format!("{name}\n等待本次任务的真实镜像产物。")) }
}

fn accelerator_label(value: &str) -> &str {
    match value {
        "auto" | "native" => "Windows 原生直通",
        "whpx" => "WHPX 硬件加速",
        "tcg" => "软件兼容模式",
        value => value,
    }
}

fn phase_stage(phase: &str) -> Option<usize> {
    if phase.starts_with("runtime") {
        Some(0)
    } else if phase.starts_with("import-inputs") || phase.starts_with("stage-inputs") || phase.starts_with("assemble") {
        Some(1)
    } else if phase.starts_with("patch:upstream-policy") || phase.starts_with("patch:policy") {
        Some(3)
    } else if phase.starts_with("patch:") {
        Some(2)
    } else if phase.starts_with("pack:") {
        Some(4)
    } else if phase.starts_with("cleanup") {
        Some(5)
    } else {
        None
    }
}

fn phase_title(phase: &str) -> String {
    if phase.starts_with("runtime") {
        "准备运行环境".into()
    } else if phase.starts_with("import-inputs") || phase.starts_with("stage-inputs") {
        "导入所选底包".into()
    } else if phase.starts_with("assemble") {
        "拼接分区工作目录".into()
    } else if let Some(module) = phase.strip_prefix("patch:") {
        let title = match module.split([':', '/']).next().unwrap_or(module) {
            "base" => "基础适配",
            "display" => "显示与亮度",
            "services" => "系统服务",
            "runtime" => "运行库",
            "tango" => "触控适配",
            "native" => "原生组件",
            "voice" => "语音服务",
            "display-stack" => "显示链路",
            "scheduler" => "性能调度",
            "camera" => "相机接入",
            "xiaomi-camera" => "小米相机",
            "dolby" => "杜比音效",
            "wallet" => "钱包与账号",
            "privacy" => "隐私与安全",
            "native-runtime" => "原生运行库",
            "health" => "电池与健康",
            "log-repairs" => "日志修复",
            "usb" => "USB 与存储",
            "upstream-policy" => "基础策略",
            "policy" => "合并策略",
            module => module,
        };
        format!("正在适配 · {title}")
    } else if let Some(partition) = phase.strip_prefix("pack:") {
        let partition = partition.split([':', '/']).next().unwrap_or(partition);
        format!("打包 {}", if partition.ends_with(".img") { partition.to_owned() } else { format!("{partition}.img") })
    } else if phase.starts_with("cleanup") {
        "清理本次临时文件".into()
    } else if phase.starts_with("estimate") {
        "估算所选目录的存储需求".into()
    } else if phase.starts_with("diagnostic") {
        "检查本地运行环境".into()
    } else {
        phase.to_owned()
    }
}

fn format_bytes(bytes: u64) -> String {
    let bytes = bytes as f64;
    if bytes >= 1_073_741_824.0 {
        format!("{:.1} GiB", bytes / 1_073_741_824.0)
    } else if bytes >= 1_048_576.0 {
        format!("{:.1} MiB", bytes / 1_048_576.0)
    } else if bytes >= 1_024.0 {
        format!("{:.1} KiB", bytes / 1_024.0)
    } else {
        format!("{bytes:.0} B")
    }
}

fn format_duration(duration: Duration) -> String {
    let seconds = duration.as_secs();
    format!("{:02}:{:02}:{:02}", seconds / 3_600, (seconds / 60) % 60, seconds % 60)
}

fn classify_log(lower: &str) -> LogLevel {
    if ["[error]", "[err]", "error:", "fatal", "traceback", "failed", "失败"]
        .iter()
        .any(|keyword| lower.contains(keyword))
    {
        LogLevel::Error
    } else if ["[warn]", "warning", "警告"].iter().any(|keyword| lower.contains(keyword)) {
        LogLevel::Warning
    } else {
        LogLevel::Info
    }
}

fn strip_terminal_controls(input: &str) -> String {
    let mut output = String::with_capacity(input.len());
    let mut chars = input.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\u{1b}' {
            match chars.next() {
                Some('[') => {
                    for next in chars.by_ref() {
                        if ('\u{40}'..='\u{7e}').contains(&next) {
                            break;
                        }
                    }
                }
                Some(']') => {
                    while let Some(next) = chars.next() {
                        if next == '\u{7}' {
                            break;
                        }
                        if next == '\u{1b}' && chars.peek() == Some(&'\\') {
                            chars.next();
                            break;
                        }
                    }
                }
                _ => {}
            }
        } else if ch == '\t' {
            output.push_str("    ");
        } else if !ch.is_control() {
            output.push(ch);
        }
    }
    output
}

fn existing_parent(path: &Path) -> Option<PathBuf> {
    path.ancestors().find(|path| !path.as_os_str().is_empty() && path.is_dir()).map(Path::to_path_buf)
}

fn resume_builds_images(out: &Path) -> bool {
    std::fs::File::open(out.join("job.json"))
        .ok()
        .and_then(|file| serde_json::from_reader::<_, serde_json::Value>(file).ok())
        .and_then(|job| job["action"].as_str().map(str::to_owned))
        .is_none_or(|action| action != "diagnose")
}

fn same_existing_path(left: &Path, right: &Path) -> bool {
    match (left.canonicalize(), right.canonicalize()) {
        (Ok(left), Ok(right)) => {
            if cfg!(windows) {
                left.to_string_lossy().eq_ignore_ascii_case(&right.to_string_lossy())
            } else {
                left == right
            }
        }
        _ => false,
    }
}

fn reveal_directory(path: &Path) -> Result<(), String> {
    if !path.is_dir() {
        return Err("输出目录尚未创建。请先开始任务或选择已有目录。".into());
    }
    #[cfg(target_os = "windows")]
    let mut command = std::process::Command::new("explorer.exe");
    #[cfg(target_os = "macos")]
    let mut command = std::process::Command::new("open");
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    let mut command = std::process::Command::new("xdg-open");
    command.arg(path).spawn().map(|_| ()).map_err(|error| format!("无法打开输出目录：{error}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app() -> PortApp {
        let cc = eframe::CreationContext::_new_kittest(egui::Context::default());
        let mut config = Config::default();
        config.out = std::env::temp_dir()
            .join("op13-gui-controller-tests-no-project")
            .to_string_lossy()
            .into_owned();
        PortApp::new(&cc, config, false)
    }

    fn send_images(app: &mut PortApp, count: usize) {
        for (index, name) in IMAGES.iter().enumerate().take(count) {
            app.apply_event(Event::Artifact {
                path: format!("C:/独立 输出/{name}"),
                bytes: 1_048_576 + index as u64,
            });
        }
    }

    fn collect_fully_visible_text(shape: &egui::Shape, clip: egui::Rect, screen: egui::Rect, output: &mut Vec<String>) {
        match shape {
            egui::Shape::Vec(shapes) => {
                for shape in shapes {
                    collect_fully_visible_text(shape, clip, screen, output);
                }
            }
            egui::Shape::Text(text) => {
                let bounds = text.visual_bounding_rect();
                let allowed = screen.intersect(clip).expand(1.5);
                if allowed.contains_rect(bounds) {
                    output.push(text.galley.job.text.clone());
                }
            }
            _ => {}
        }
    }

    #[test]
    fn security_patch_monitor_shows_six_reported_dates_or_placeholders_at_supported_sizes() {
        for (width, height) in [(1320.0, 740.0), (1120.0, 680.0), (820.0, 650.0), (880.0, 493.0), (700.0, 500.0), (560.0, 360.0)] {
            let mut app = app();
            let ctx = egui::Context::default();
            configure_fonts(&ctx);
            configure_style(&ctx);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, Vec2::new(width, height));
            let snap = |app: &mut PortApp| {
                let mut out = egui::FullOutput::default();
                for _ in 0..3 {
                    out.drop_without_applying_deltas();
                    out = ctx.run_ui(egui::RawInput { screen_rect: Some(screen), ..Default::default() }, |root| {
                        app.title_bar(root);
                        app.action_bar(root);
                        egui::CentralPanel::default().frame(egui::Frame::new().inner_margin(Margin::symmetric(20, 14)))
                            .show(root, |ui| app.workspace(ui));
                    });
                }
                let mut text = Vec::new();
                for item in &out.shapes { collect_fully_visible_text(&item.shape, item.clip_rect, screen, &mut text); }
                out.drop_without_applying_deltas();
                text
            };
            let dates = ["2025-04-01", "2026-01-05", "2025-06-01", "2026-02-05", "2025-07-05", "2026-03-01"];
            let blank = snap(&mut app);
            assert_eq!(blank.iter().filter(|s| s.as_str() == "—").count(), 6, "{width}×{height}: {blank:?}");
            app.apply_event(Event::SecurityPatch(serde_json::json!({"target":"not a displayed date", "partitions":{
                "system":{"before":dates[0],"after":dates[1]}, "product":{"before":dates[2],"after":dates[3]},
                "vendor":{"before":dates[4],"after":dates[5]}}})));
            let text = snap(&mut app);
            for s in ["安全补丁日期", "分区", "修改前", "修改后", "system", "product", "vendor"].iter().chain(dates.iter()) {
                assert!(text.iter().any(|line| line == *s), "{width}×{height} {s}: {text:?}");
            }
            app.apply_event(Event::SecurityPatch(serde_json::json!({"target":dates[1],"partitions":{"product":{"before":dates[2], "after":null}}})));
            let partial = snap(&mut app);
            assert_eq!(partial.iter().filter(|s| s.as_str()=="—").count(), 5);
            assert!(!partial.iter().any(|s| s==dates[1] || s==dates[0]));
            // Preflight rejects an empty output before an engine worker could run.
            app.config.out.clear();
            let (tx, rx) = mpsc::channel();
            tx.send(Event::SecurityPatch(serde_json::json!({"partitions":{"system":{"before":dates[0]}}}))).unwrap();
            app.events = Some(rx);
            app.start(Operation::Build, &ctx);
            app.poll_engine(&ctx);
            let reset = snap(&mut app);
            assert_eq!(reset.iter().filter(|s| s.as_str()=="—").count(), 6);
        }
    }

    #[test]
    fn custom_security_patch_preview_and_calendar_modal_render_cleanly() {
        assert_eq!(security_patch::weekday_mon0(2026, 12, 1), 1); // Tuesday (Mon=0)
        assert_eq!(security_patch::weekday_mon0(2026, 12, 3), 3); // Thursday (Mon=0)
        let mut app = app();
        let ctx = egui::Context::default();
        configure_fonts(&ctx);
        configure_style(&ctx);
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, Vec2::new(1320.0, 740.0));
        app.config.security_patch_date = Some("2026-12-01".into());
        app.open_security_patch_picker();
        assert!(app.security_patch.picker_open);
        assert_eq!(app.security_patch.view_year, 2026);
        assert_eq!(app.security_patch.view_month, 12);

        let mut out = egui::FullOutput::default();
        for _ in 0..3 {
            out.drop_without_applying_deltas();
            out = ctx.run_ui(egui::RawInput { screen_rect: Some(screen), ..Default::default() }, |root| {
                app.title_bar(root);
                app.action_bar(root);
                egui::CentralPanel::default().frame(egui::Frame::new().inner_margin(Margin::symmetric(20, 14)))
                    .show(root, |ui| app.workspace(ui));
                app.security_patch_modal(&ctx);
            });
        }
        let mut text = Vec::new();
        for item in &out.shapes { collect_fully_visible_text(&item.shape, item.clip_rect, screen, &mut text); }
        out.drop_without_applying_deltas();
        for expected in ["安全补丁日期", "自定义", "安全补丁日期设置", "默认（取最大）", "自定义指定日期", "当月 1 号", "当月 5 号"] {
            assert!(text.iter().any(|line| line == expected), "missing {expected} in {text:?}");
        }
        assert!(text.iter().filter(|s| s.as_str() == "2026-12-01").count() >= 3, "expected 3 custom after cells: {text:?}");
    }

    #[test]
    fn active_theme_reset_rejects_pending_wallpaper_decode() {
        let ctx = egui::Context::default();
        let mut app = app();
        app.appearance.preset = visuals::ThemePreset::Amethyst;
        app.appearance.theme = visuals::ThemeMode::Dark;
        app.active_preset = visuals::ThemePreset::Amethyst;
        app.active_dark = true;
        ctx.set_theme(egui::Theme::Dark);
        app.appearance.scene_mut(false).path = Some("E:/壁纸/紫晶白天.jpg".into());
        app.appearance.scene_mut(true).path = Some("E:/壁纸/紫晶夜间.mp4".into());
        app.active_background = app.appearance.scene(true).path.clone();
        app.background_busy = true;
        app.background_request = 12;
        let revision = app.materials.revision;
        app.ui_sender.send(UiEvent::BackgroundLoaded {
            request: 12, preset: visuals::ThemePreset::Amethyst, dark: true, reset_crop: true,
            result: Ok(Some(LoadedWallpaper {
                path: PathBuf::from("E:/壁纸/迟到的旧图.jpg"), label: "旧图".into(),
                image: egui::ColorImage::new([2, 2], vec![Color32::RED; 4]), video: None,
            })),
        }).unwrap();
        app.reset_theme_defaults(&ctx, visuals::ThemePreset::Amethyst);
        assert!(app.appearance.theme == visuals::ThemeMode::Dark);
        assert!(app.active_dark);
        assert_eq!(app.background_request, 13);
        assert!(!app.background_busy);
        assert_eq!(app.materials.revision, revision + 1);
        app.poll_ui(&ctx);
        app.sync_appearance(&ctx);
        assert!(app.active_background.is_none());
        assert_eq!(app.background_label, visuals::ThemePreset::Amethyst.backdrop_label(true));
        assert_eq!(app.materials.revision, revision + 1);
        assert_eq!(app.background_request, 13);
        for dark in [false, true] {
            assert!(app.appearance.scene(dark).path.is_none());
            assert!(app.appearance.scene(dark).crop == visuals::Crop::default());
        }
    }

    #[test]
    fn inactive_theme_reset_keeps_pending_active_wallpaper() {
        let ctx = egui::Context::default();
        let mut app = app();
        app.appearance.preset = visuals::ThemePreset::Amethyst;
        app.appearance.scene_mut(false).path = Some("E:/壁纸/紫晶白天.jpg".into());
        app.appearance.scene_mut(true).path = Some("E:/壁纸/紫晶夜间.mp4".into());
        app.appearance.preset = visuals::ThemePreset::Cloud;
        app.appearance.theme = visuals::ThemeMode::Light;
        app.active_preset = visuals::ThemePreset::Cloud;
        app.active_dark = false;
        ctx.set_theme(egui::Theme::Light);
        app.appearance.scene_mut(false).path = Some("E:/壁纸/云境.jpg".into());
        app.appearance.scene_mut(false).crop = visuals::Crop { zoom: 1.7, x: 0.2, y: -0.3 };
        app.active_background = app.appearance.scene(false).path.clone();
        app.background_label = "正在使用的云境".into();
        app.background_busy = true;
        app.background_request = 7;
        let revision = app.materials.revision;
        app.ui_sender.send(UiEvent::BackgroundLoaded {
            request: 7, preset: visuals::ThemePreset::Cloud, dark: false, reset_crop: false,
            result: Ok(Some(LoadedWallpaper {
                path: PathBuf::from("E:/壁纸/云境新图.jpg"), label: "云境新图".into(),
                image: egui::ColorImage::new([2, 2], vec![Color32::BLUE; 4]), video: None,
            })),
        }).unwrap();
        app.reset_theme_defaults(&ctx, visuals::ThemePreset::Amethyst);
        assert_eq!(app.appearance.preset, visuals::ThemePreset::Cloud);
        assert!(app.appearance.theme == visuals::ThemeMode::Light);
        assert_eq!(app.active_preset, visuals::ThemePreset::Cloud);
        assert!(!app.active_dark);
        assert_eq!(app.active_background.as_deref(), Some("E:/壁纸/云境.jpg"));
        assert_eq!(app.background_label, "正在使用的云境");
        assert_eq!(app.background_request, 7);
        assert!(app.background_busy);
        assert_eq!(app.materials.revision, revision);
        app.poll_ui(&ctx);
        assert_eq!(app.active_background.as_deref(), Some("E:/壁纸/云境新图.jpg"));
        assert_eq!(app.background_label, "云境新图");
        assert_eq!(app.materials.revision, revision + 1);
        assert!(app.appearance.scene(false).crop == visuals::Crop { zoom: 1.7, x: 0.2, y: -0.3 });
        app.appearance.preset = visuals::ThemePreset::Amethyst;
        for dark in [false, true] { assert!(app.appearance.scene(dark).path.is_none()); }
    }

    #[test]
    fn notifications_keep_semantics_across_preset_and_mode_changes() {
        let mut app = app();
        app.active_preset = visuals::ThemePreset::Amethyst;
        app.active_dark = true;
        let dark = visuals::Palette::for_preset(app.active_preset, true);
        let light = visuals::Palette::for_preset(visuals::ThemePreset::Rose, false);
        for (source, expected) in [(dark.accent, light.accent), (dark.error, light.error), (dark.good, light.good), (dark.warning, light.warning)] {
            app.notice("通知", source);
            assert_eq!(app.notice.as_ref().unwrap().tone.color(light), expected);
        }
    }

    #[test]
    fn operation_success_requires_all_five_nonempty_images_for_build_completion() {
        let mut app = app();
        app.operation = Some(Operation::Build);
        app.expects_images = true;
        send_images(&mut app, 4);
        app.apply_event(Event::Artifact {
            path: "C:/独立 输出/odm.img".into(),
            bytes: 0,
        });
        app.apply_event(Event::Finished {
            success: true,
            message: "引擎操作返回成功".into(),
        });
        assert!(!app.image_build_complete);
        assert!(matches!(app.state, TaskState::Failed));
        assert_eq!(app.image_count(), 4);

        app.apply_event(Event::Artifact {
            path: "C:/独立 输出/odm.img".into(),
            bytes: 2_097_152,
        });
        app.apply_event(Event::Finished {
            success: true,
            message: "五大镜像生成完成".into(),
        });
        assert!(app.image_build_complete);
        assert_eq!(app.image_count(), 5);
    }

    #[test]
    fn estimate_and_diagnosis_do_not_complete_a_previous_image_build() {
        for operation in [Operation::Estimate, Operation::Diagnose] {
            let mut app = app();
            send_images(&mut app, 5);
            app.operation = Some(operation);
            app.apply_event(Event::Finished {
                success: true,
                message: "操作完成".into(),
            });
            assert!(matches!(app.state, TaskState::Succeeded));
            assert!(!app.image_build_complete);
            assert_eq!(app.state_label(), "操作完成");
        }
    }

    #[test]
    fn cancellation_request_does_not_hide_an_independent_failure() {
        let mut app = app();
        app.state = TaskState::Running;
        app.request_cancel();
        app.apply_event(Event::Finished {
            success: false,
            message: "虚拟机意外退出：输入文件无法读取".into(),
        });
        assert!(matches!(app.state, TaskState::Failed));

        app.apply_event(Event::Finished {
            success: false,
            message: "任务已取消，可继续构建".into(),
        });
        assert!(matches!(app.state, TaskState::Cancelled));
    }

    #[test]
    fn long_unicode_log_bursts_preserve_latest_rows_and_display_limits() {
        let mut app = app();
        let burst = (1..=7_500)
            .map(|index| format!("[INFO] 路径 C:/中文 空格/文件-{index}，正在适配"))
            .collect::<Vec<_>>()
            .join("\n");
        app.apply_event(Event::Log(burst));
        assert_eq!(app.logs.len(), LOG_LIMIT);
        assert_eq!(app.log_sequence, 7_500);
        assert_eq!(app.logs.front().unwrap().sequence, 1_501);
        assert!(app.logs.back().unwrap().text.contains("文件-7500"));

        let long_line = format!("\u{1b}[31m[ERROR] {}\u{1b}[0m", "中文路径".repeat(8_000));
        app.apply_event(Event::Log(long_line));
        assert_eq!(app.logs.len(), LOG_LIMIT);
        let row = app.logs.back().unwrap();
        assert!(matches!(row.level, LogLevel::Error));
        assert!(!row.text.contains('\u{1b}'));
        assert!(row.text.ends_with("（完整内容见导出日志）"));
        assert!(row.text.chars().count() < LOG_LINE_LIMIT + 32);
        assert!(app.log_bytes <= LOG_BYTE_LIMIT);

        let worst_line = "中文路径".repeat(3_000);
        for _ in 0..1_000 {
            app.apply_event(Event::Log(worst_line.clone()));
        }
        assert!(app.log_bytes <= LOG_BYTE_LIMIT);
        assert!(app.logs.len() < LOG_LIMIT);
    }

    #[test]
    fn reaching_a_later_phase_does_not_imply_previous_phase_success() {
        let mut app = app();
        app.operation = Some(Operation::Resume);
        app.expects_images = true;
        app.apply_event(Event::Phase("pack:system/export".into()));
        assert_eq!(app.current_stage, Some(4));
        assert!(app.reached[4]);
        assert!(!app.reached[0]);
        assert!(!app.reached[3]);
        assert!(!app.image_build_complete);
    }

    #[test]
    fn compact_scaled_windows_keep_every_action_visible() {
        for width in [520.0, 724.0, 820.0, 1_320.0] {
            let mut app = app();
            let context = egui::Context::default();
            configure_fonts(&context);
            configure_style(&context);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, Vec2::new(width, 620.0));
            let mut result = egui::FullOutput::default();
            for _ in 0..3 {
                result.drop_without_applying_deltas();
                result = context.run_ui(egui::RawInput { screen_rect: Some(screen), ..Default::default() }, |ui| app.action_bar(ui));
            }
            let mut text = Vec::new();
            for clipped in &result.shapes {
                collect_fully_visible_text(&clipped.shape, clipped.clip_rect, screen, &mut text);
            }
            result.drop_without_applying_deltas();
            for action in ["估算空间", "环境诊断", "继续构建", "开始构建"] {
                assert!(text.iter().any(|item| item.contains(action)), "action {action} is outside compact window width {width}: {text:?}");
            }
        }
    }

    #[test]
    fn workspace_1320x740_and_820x650_and_z150_fit_without_clipping_cards_or_header_mode() {
        for (width, height, dark, expected_mode_text, expect_two_col) in [
            (1_320.0_f32, 740.0_f32, true, "深色", true),
            (1_320.0_f32, 740.0_f32, false, "浅色", true),
            (820.0_f32, 650.0_f32, true, "深色", false),
            (880.0_f32, 493.0_f32, true, "深色", false),
        ] {
            let mut app = app();
            app.appearance.preset = visuals::ThemePreset::Amethyst;
            app.appearance.theme = if dark { visuals::ThemeMode::Dark } else { visuals::ThemeMode::Light };
            let context = egui::Context::default();
            configure_fonts(&context);
            configure_style(&context);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, Vec2::new(width, height));
            let mut result = egui::FullOutput::default();
            for _ in 0..3 {
                result.drop_without_applying_deltas();
                result = context.run_ui(egui::RawInput { screen_rect: Some(screen), ..Default::default() }, |root| {
                    let ctx = root.ctx().clone();
                    app.sync_appearance(&ctx);
                    app.materials.prepare(root, &app.appearance);
                    app.title_bar(root);
                    app.action_bar(root);
                    egui::CentralPanel::default().frame(egui::Frame::new().inner_margin(Margin::symmetric(20, 14))).show(root, |ui| {
                        app.workspace(ui);
                    });
                });
            }
            let mut text = Vec::new();
            for clipped in &result.shapes {
                collect_fully_visible_text(&clipped.shape, clipped.clip_rect, screen, &mut text);
            }
            result.drop_without_applying_deltas();
            for required in ["HyperOS 构建器", "深紫", expected_mode_text, "构建状态", "运行日志", "估算空间", "环境诊断", "继续构建", "开始构建"] {
                assert!(
                    text.iter().any(|item| item.contains(required)),
                    "{width}x{height} dark={dark} missing or clipped '{required}': {text:?}"
                );
            }
            if expect_two_col {
                assert!(text.iter().any(|item| item.contains("输入与输出")), "{width}x{height} missing left source_card");
                assert!(text.iter().any(|item| item.contains("运行资源")), "{width}x{height} missing bottom resources_card");
            } else {
                for tab in ["任务监视", "运行日志", "输入与设置"] {
                    assert!(text.iter().any(|item| item.contains(tab)), "{width}x{height} missing compact tab {tab}");
                }
            }
        }
    }

    #[test]
    fn appearance_modal_820x650_and_1320x740_keeps_all_themes_and_inline_resets_unclipped() {
        for (width, height) in [(820.0_f32, 650.0_f32), (1_320.0_f32, 740.0_f32)] {
            let mut app = app();
            app.appearance.preset = visuals::ThemePreset::Amethyst;
            app.appearance.theme = visuals::ThemeMode::Dark;
            app.appearance_open = true;
            let context = egui::Context::default();
            configure_fonts(&context);
            configure_style(&context);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, Vec2::new(width, height));
            let mut result = egui::FullOutput::default();
            for _ in 0..3 {
                result.drop_without_applying_deltas();
                result = context.run_ui(egui::RawInput { screen_rect: Some(screen), ..Default::default() }, |root| {
                    let ctx = root.ctx().clone();
                    app.sync_appearance(&ctx);
                    app.materials.prepare(root, &app.appearance);
                    app.appearance_panel(&ctx);
                });
            }
            let mut text = Vec::new();
            for clipped in &result.shapes {
                collect_fully_visible_text(&clipped.shape, clipped.clip_rect, screen, &mut text);
            }
            result.drop_without_applying_deltas();
            for preset in visuals::ThemePreset::ALL {
                assert!(
                    text.iter().any(|item| item == preset.label()),
                    "appearance modal at {width}x{height} clipped preset card '{}': {text:?}",
                    preset.label()
                );
            }
            let reset_count = text.iter().filter(|item| item.as_str() == "重置").count();
            assert_eq!(
                reset_count,
                visuals::ThemePreset::ALL.len(),
                "all 8 inline per-theme reset actions must be 100% unclipped above the fold at {width}x{height}, got {reset_count}"
            );
            assert!(
                text.iter().any(|item| item.contains("构图预览")),
                "crop preview heading must remain visible above the fold at {width}x{height}"
            );
        }
    }

    fn collect_clipped_capsules_and_shadows(
        shape: &egui::Shape,
        clip: egui::Rect,
        screen: egui::Rect,
        clipped_pills: &mut Vec<egui::Rect>,
        tight_shadow_boxes: &mut Vec<(egui::Rect, egui::Rect)>,
    ) {
        match shape {
            egui::Shape::Vec(shapes) => {
                for inner in shapes {
                    collect_clipped_capsules_and_shadows(inner, clip, screen, clipped_pills, tight_shadow_boxes);
                }
            }
            egui::Shape::Rect(rect_shape) => {
                // Check capsule pills (corner radius >= 10, height <= 28) inside screen bounds.
                let r = rect_shape.rect;
                if r.height() >= 18.0 && r.height() <= 28.0 && rect_shape.corner_radius.nw >= 10 && screen.contains_rect(r) {
                    let allowed = screen.intersect(clip).expand(0.5);
                    if !allowed.contains_rect(r) {
                        clipped_pills.push(r);
                    }
                }
            }
            egui::Shape::Callback(cb) => {
                // Glass callbacks expand their rect for drop shadows; clip must not chop all 4 sides tightly inside callback rect.
                let allowed = screen.intersect(clip);
                let cb_rect = cb.rect;
                if cb_rect.width() > 120.0 && cb_rect.height() > 60.0 {
                    let chopped_left = allowed.left() > cb_rect.left() + 8.0 && cb_rect.left() > screen.left() + 8.0;
                    let chopped_right = allowed.right() < cb_rect.right() - 8.0 && cb_rect.right() < screen.right() - 8.0;
                    let chopped_top = allowed.top() > cb_rect.top() + 8.0 && cb_rect.top() > screen.top() + 40.0;
                    if chopped_left || chopped_right || chopped_top {
                        tight_shadow_boxes.push((cb_rect, allowed));
                    }
                }
            }
            _ => {}
        }
    }

    #[test]
    fn expanded_advanced_failed_state_and_card_shadows_never_clip() {
        for (width, height, dark) in [
            (1_536.0_f32, 864.0_f32, false),
            (1_320.0_f32, 740.0_f32, false),
            (1_320.0_f32, 740.0_f32, true),
            (1_056.0_f32, 620.0_f32, false),
        ] {
            let mut app = app();
            app.appearance.preset = visuals::ThemePreset::Aurora;
            app.appearance.theme = if dark { visuals::ThemeMode::Dark } else { visuals::ThemeMode::Light };
            app.config.cpus = 12;
            app.config.memory_mb = 8_192;
            app.advanced_open = true;
            app.state = TaskState::Failed;
            app.result_message = "patch:services failed with exit 1".into();
            let context = egui::Context::default();
            configure_fonts(&context);
            configure_style(&context);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, Vec2::new(width, height));
            let mut result = egui::FullOutput::default();
            for _ in 0..3 {
                result.drop_without_applying_deltas();
                result = context.run_ui(egui::RawInput { screen_rect: Some(screen), ..Default::default() }, |root| {
                    let ctx = root.ctx().clone();
                    app.sync_appearance(&ctx);
                    app.materials.prepare(root, &app.appearance);
                    app.title_bar(root);
                    app.action_bar(root);
                    egui::CentralPanel::default().frame(egui::Frame::new().inner_margin(Margin::symmetric(20, 14))).show(root, |ui| {
                        app.workspace(ui);
                    });
                });
            }
            let mut text = Vec::new();
            let mut clipped_pills = Vec::new();
            let mut tight_shadow_boxes = Vec::new();
            for clipped in &result.shapes {
                collect_fully_visible_text(&clipped.shape, clipped.clip_rect, screen, &mut text);
                collect_clipped_capsules_and_shadows(
                    &clipped.shape,
                    clipped.clip_rect,
                    screen,
                    &mut clipped_pills,
                    &mut tight_shadow_boxes,
                );
            }
            result.drop_without_applying_deltas();
            for required in ["12 核 · 8 GiB", "已解包目录", "需要处理", "复制原因", "打开输出目录"] {
                assert!(
                    text.iter().any(|item| item == required),
                    "{width}x{height} dark={dark} missing or clipped '{required}': {text:?}"
                );
            }
            assert!(
                clipped_pills.is_empty(),
                "{width}x{height} dark={dark} clipped capsule borders: {clipped_pills:?}"
            );
            assert!(
                tight_shadow_boxes.is_empty(),
                "{width}x{height} dark={dark} glass card drop shadows clipped to rectangular box: {tight_shadow_boxes:?}"
            );
        }
    }
}
