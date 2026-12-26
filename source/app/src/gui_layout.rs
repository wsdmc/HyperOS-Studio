//! Responsive presentation of the shared, real task controller.

use super::*;

impl PortApp {
    pub(super) fn title_bar(&mut self, root: &mut Ui) {
        let p = visuals::palette(root);
        let dark = root.visuals().dark_mode;
        let ctx = root.ctx().clone();
        egui::Panel::top("native-title")
            .exact_size(34.0)
            .show_separator_line(false)
            .frame(egui::Frame::new()
                .fill(Color32::from_rgba_unmultiplied(p.background.r(), p.background.g(), p.background.b(), if dark { 204 } else { 196 }))
                .inner_margin(Margin { left: 20, right: 6, top: 0, bottom: 0 }))
            .show(root, |ui| {
                ui.spacing_mut().item_spacing = Vec2::ZERO;
                let maximized = ctx.input(|input| input.viewport().maximized.unwrap_or(false));
                ui.horizontal(|ui| {
                    let (dot_rect, _) = ui.allocate_exact_size(Vec2::new(10.0, 34.0), Sense::hover());
                    ui.painter().circle_filled(egui::pos2(dot_rect.left() + 3.0, dot_rect.center().y), 2.8, p.accent);
                    ui.add(egui::Label::new(RichText::new("HYPEROS STUDIO").size(10.5).strong().color(p.secondary)).selectable(false));
                    ui.add_space(8.0);
                    ui.add(egui::Label::new(RichText::new("WORKBENCH").monospace().size(9.5).color(p.muted)).selectable(false));
                    let width = (ui.available_width() - 134.0).max(0.0);
                    let (drag_rect, drag) = ui.allocate_exact_size(Vec2::new(width, 34.0), Sense::click_and_drag());
                    if drag.drag_started() { ctx.send_viewport_cmd(egui::ViewportCommand::StartDrag); }
                    if drag.double_clicked() { ctx.send_viewport_cmd(egui::ViewportCommand::Maximized(!maximized)); }
                    let _ = drag_rect;
                    if visuals::window_control(ui, 0, maximized).clicked() { ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(true)); }
                    if visuals::window_control(ui, 1, maximized).clicked() { ctx.send_viewport_cmd(egui::ViewportCommand::Maximized(!maximized)); }
                    if visuals::window_control(ui, 2, maximized).clicked() {
                        if self.busy() { self.close_dialog = true; } else { ctx.send_viewport_cmd(egui::ViewportCommand::Close); }
                    }
                });
            });
    }

    fn header(&mut self, ui: &mut Ui, compact: bool) {
        let height = if compact { 66.0 } else { 82.0 };
        let show_subtitle = ui.available_width() >= 560.0;
        visuals::fixed_row(ui, height, |ui| {
            let p = visuals::palette(ui);
            visuals::app_mark(ui, if compact { 64.0 } else { 80.0 });
            ui.add_space(12.0);
            ui.vertical(|ui| {
                ui.spacing_mut().item_spacing.y = 2.0;
                ui.add_space(if show_subtitle { if compact { 12.0 } else { 18.0 } } else { if compact { 20.0 } else { 26.0 } });
                ui.label(RichText::new("HyperOS 构建器").size(if compact { 20.5 } else { 24.5 }).strong().color(p.text));
                if show_subtitle {
                    ui.label(RichText::new("OnePlus 13 · HyperOS 4 离线系统移植工作台").size(11.5).color(p.muted));
                }
            });
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                ui.spacing_mut().item_spacing.x = 7.0;
                if header_icon_button(ui, '\u{e434}', "外观与壁纸").clicked() {
                    self.appearance_open = true;
                }
                if self.video.is_some() {
                    let paused = self.appearance.video_paused || !self.motion;
                    if header_pill(ui, None, None, if paused { "播放" } else { "暂停" }).on_hover_text("播放或暂停动态视频壁纸").clicked() {
                        self.appearance.video_paused = !paused;
                        if paused { self.motion = true; }
                        self.save_appearance();
                    }
                }
                if header_mode_pill(ui, self.active_dark)
                    .on_hover_text(if self.active_dark { "当前为深色模式 · 点击切换为浅色" } else { "当前为浅色模式 · 点击切换为深色" })
                    .clicked()
                {
                    self.appearance.theme = if self.active_dark { visuals::ThemeMode::Light } else { visuals::ThemeMode::Dark };
                    self.appearance_changed();
                    ui.ctx().request_repaint();
                }
                if header_pill(ui, Some(p.accent), None, self.appearance.preset.label()).on_hover_text("当前主题配色 · 点击打开外观与壁纸").clicked() {
                    self.appearance_open = true;
                }
            });
        });
    }

    pub(super) fn appearance_panel(&mut self, ctx: &egui::Context) {
        if !self.appearance_open { return; }
        let p = visuals::context_palette(ctx);
        let viewport = ctx.viewport_rect();
        let width = (viewport.width() - 88.0).clamp(280.0, 790.0);
        let height = (viewport.height() - 60.0).max(250.0);
        let scroll_height = (height - 80.0).max(160.0);
        let mut close = false;
        let mut changed = false;
        let mut pick = false;
        let mut restore = false;
        let mut reset_theme = None;
        let modal_id = egui::Id::unique("appearance-sheet");
        let modal = egui::Modal::new(modal_id)
            .area(egui::Modal::default_area(modal_id).default_size(Vec2::new(width + 40.0, height)))
            .frame(visuals::opaque_pane(ctx, Margin::symmetric(20, 16)))
            .backdrop_color(Color32::from_black_alpha(if self.active_dark { 142 } else { 88 }))
            .show(ctx, |ui| {
                ui.set_width(width);
                ui.spacing_mut().item_spacing = Vec2::new(10.0, 6.0);
                visuals::fixed_row(ui, 30.0, |ui| {
                    ui.label(RichText::new("外观与壁纸").size(19.0).strong().color(p.text));
                    ui.add_space(6.0);
                    ui.label(RichText::new(format!("{} · {}", self.appearance.preset.label(), if self.active_dark { "深色" } else { "浅色" })).size(11.5).color(p.muted));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        close = accent_pill_button(ui, "完成").clicked();
                    });
                });
                ui.add_space(4.0);
                subtle_divider(ui);
                ui.add_space(4.0);
                egui::ScrollArea::vertical().id_salt("appearance-scroll")
                    .scroll_bar_visibility(egui::scroll_area::ScrollBarVisibility::AlwaysHidden)
                    .max_height(scroll_height).min_scrolled_height(scroll_height).auto_shrink([false, false]).show(ui, |ui| {
                    ui.set_max_width(width);
                    visuals::fixed_row(ui, SEGMENTED_ROW_HEIGHT, |ui| {
                        ui.label(RichText::new("明暗模式").size(13.5).strong().color(p.text));
                        ui.add_space(6.0);
                        ui.label(RichText::new("所有配色支持深浅自由互换").size(11.0).color(p.muted));
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            changed |= segmented_pills(
                                ui,
                                "theme-mode-segment",
                                &[(visuals::ThemeMode::Light, "浅色"), (visuals::ThemeMode::Dark, "深色"), (visuals::ThemeMode::System, "跟随系统")],
                                &mut self.appearance.theme,
                            );
                        });
                    });
                    ui.add_space(6.0);
                    self.pointer_controls(ui, &mut changed);
                    ui.add_space(8.0);
                    subtle_divider(ui);
                    ui.add_space(6.0);
                    changed |= self.theme_gallery(ui, width, &mut reset_theme);
                    ui.label(RichText::new("每款配色的浅色与深色模式独立记住壁纸和构图；恢复默认仅重置对应主题，不影响其他主题。").size(11.0).color(p.muted));
                    ui.add_space(8.0);
                    subtle_divider(ui);
                    ui.add_space(8.0);
                    if width >= 660.0 {
                        let controls_width = 292.0;
                        let preview_width = width - controls_width - 20.0;
                        ui.horizontal_top(|ui| {
                            ui.vertical(|ui| {
                                ui.set_width(preview_width);
                                changed |= self.appearance_preview(ui, preview_width, viewport.aspect_ratio());
                            });
                            ui.add_space(10.0);
                            ui.vertical(|ui| {
                                ui.set_width(controls_width);
                                self.appearance_controls(ui, &mut changed, &mut pick, &mut restore);
                            });
                        });
                    } else {
                        changed |= self.appearance_preview(ui, width, viewport.aspect_ratio());
                        ui.add_space(12.0);
                        self.appearance_controls(ui, &mut changed, &mut pick, &mut restore);
                    }
                    ui.add_space(10.0);
                });
            });
        if changed { self.appearance_changed(); ctx.request_repaint(); }
        if let Some(preset) = reset_theme { self.reset_theme_defaults(ctx, preset); }
        if pick { self.pick_background(ctx); }
        if restore { self.restore_background(ctx); }
        if close || modal.should_close() { self.appearance_open = false; self.save_appearance(); }
    }

    fn theme_gallery(&mut self, ui: &mut Ui, width: f32, reset_theme: &mut Option<visuals::ThemePreset>) -> bool {
        let mut changed = false;
        let p = visuals::palette(ui);
        visuals::fixed_row(ui, 26.0, |ui| {
            ui.label(RichText::new("主题配色").size(13.5).strong().color(p.text));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if small_button(ui, "恢复当前主题默认").on_hover_text(format!("恢复{}的明暗壁纸、构图和推荐明暗模式；保留跟随系统", self.appearance.preset.label())).clicked() {
                    *reset_theme = Some(self.appearance.preset);
                }
            });
        });
        let columns = if width >= 620.0 { 4 } else if width >= 480.0 { 3 } else { 2 };
        let gap = 8.0;
        let tile_width = (width - gap * (columns - 1) as f32) / columns as f32;
        ui.spacing_mut().item_spacing = Vec2::new(gap, 7.0);
        for row in visuals::ThemePreset::ALL.chunks(columns) {
            ui.horizontal(|ui| {
                for &preset in row {
                    ui.push_id(preset.key(), |ui| {
                        let selected = preset == self.appearance.preset;
                        let customized = self.appearance.is_preset_customized(preset);
                        let dark = if selected || self.appearance.theme == visuals::ThemeMode::System { self.active_dark } else { preset.preferred_dark() };
                        let outcome = visuals::theme_swatch(ui, preset, selected, customized, dark, tile_width);
                        if outcome.reset {
                            *reset_theme = Some(preset);
                        } else if outcome.select && !selected {
                            self.appearance.preset = preset;
                            if self.appearance.theme != visuals::ThemeMode::System { self.appearance.theme = preset.preferred_mode(); }
                            changed = true;
                        }
                    });
                }
            });
        }
        changed
    }

    fn appearance_preview(&mut self, ui: &mut Ui, width: f32, aspect: f32) -> bool {
        let p = visuals::palette(ui);
        let before = self.appearance.scene(self.active_dark).crop;
        ui.label(RichText::new("构图预览").size(13.5).strong().color(p.text));
        let follow = if self.motion { self.appearance.parallax } else { 0.0 };
        self.materials.preview(ui, &mut self.appearance.scene_mut(self.active_dark).crop, width, aspect, follow);
        ui.label(RichText::new("拖动画面调整焦点位置，预览框保持当前窗口长宽比。").size(11.0).color(p.muted));
        let crop = &mut self.appearance.scene_mut(self.active_dark).crop;
        ui.add(egui::Slider::new(&mut crop.zoom, 1.0..=3.0).text("缩放").fixed_decimals(2));
        ui.add(egui::Slider::new(&mut crop.x, -1.0..=1.0).text("水平构图").fixed_decimals(2));
        ui.add(egui::Slider::new(&mut crop.y, -1.0..=1.0).text("垂直构图").fixed_decimals(2));
        if small_button(ui, "重置构图").clicked() { *crop = visuals::Crop::default(); }
        let changed = before != *crop;
        ui.add_space(8.0);
        ui.add(egui::Label::new(RichText::new(&self.background_label).size(12.0).strong().color(p.secondary)).truncate());
        if let Some(path) = &self.active_background {
            ui.add(egui::Label::new(RichText::new(Path::new(path).file_name().unwrap_or_default().to_string_lossy()).monospace().size(10.5).color(p.muted)).truncate()).on_hover_text(path);
        }
        if let Some(video) = &self.video {
            let status = video.status();
            ui.label(RichText::new(format!("{} · {} × {} · {}", status.kind, status.width, status.height,
                if !self.motion { "动效已关闭" } else if self.appearance.video_paused { "已暂停" } else { "循环播放" })).monospace().size(11.0).color(p.muted));
            let paused = self.appearance.video_paused || !self.motion;
            if small_button(ui, if paused { "播放壁纸" } else { "暂停壁纸" }).clicked() {
                self.appearance.video_paused = !paused;
                if paused { self.motion = true; }
                self.appearance_changed();
            }
            if let Some(error) = status.error { ui.label(RichText::new(error).size(11.0).color(p.error)); }
        }
        changed
    }

    fn appearance_controls(&mut self, ui: &mut Ui, changed: &mut bool, pick: &mut bool, restore: &mut bool) {
        let p = visuals::palette(ui);
        ui.label(RichText::new(format!("{} · {}壁纸", self.appearance.preset.label(), if self.active_dark { "深色" } else { "浅色" })).size(13.5).strong().color(p.text));
        ui.horizontal_wrapped(|ui| {
            *pick |= ui.add_enabled(!self.background_busy && !self.dialog_busy, accent_pill_widget(ui, "选择本地壁纸…")).clicked();
            *restore |= ui.add_enabled(!self.background_busy && self.active_background.is_some(), small_button_widget(ui, "恢复此模式壁纸")).on_hover_text("仅恢复当前浅色或深色模式的内置壁纸和构图").clicked();
        });
        ui.label(RichText::new("支持 JPG / PNG、本地视频与 Wallpaper Engine MPKG").size(10.5).color(p.muted));
        if self.background_busy { ui.label(RichText::new("正在读取壁纸…").size(11.0).color(p.accent)); }
        ui.add_space(8.0);
        subtle_divider(ui);
        ui.add_space(6.0);
        ui.label(RichText::new("主页动效").size(13.5).strong().color(p.text));
        *changed |= ui.checkbox(&mut self.motion, "界面动效").changed();
        *changed |= ui.add(egui::Slider::new(&mut self.appearance.chrome, 0.3..=1.0).text("背景衬色").fixed_decimals(2)).changed();
        if self.video.is_some() { *changed |= ui.add(egui::Slider::new(&mut self.appearance.video_fps, 12..=30).text("视频帧率")).changed(); }
        ui.add_space(8.0);
        subtle_divider(ui);
        ui.add_space(6.0);
        ui.label(RichText::new("液态玻璃材质").size(13.5).strong().color(p.text));
        *changed |= ui.add_enabled(self.materials.supports_glass(), egui::Checkbox::new(&mut self.soft_effects, "启用液态玻璃")).changed();
        ui.add_enabled_ui(self.soft_effects && self.materials.supports_glass(), |ui| {
            *changed |= ui.add(egui::Slider::new(&mut self.appearance.blur, 0.0..=24.0).text("模糊半径").fixed_decimals(1)).changed();
            *changed |= ui.add(egui::Slider::new(&mut self.appearance.refraction, 0.0..=90.0).text("边缘折射").fixed_decimals(0)).changed();
            *changed |= ui.add(egui::Slider::new(&mut self.appearance.tint, 0.2..=0.9).text("材质衬色").fixed_decimals(2)).changed();
            *changed |= ui.add(egui::Slider::new(&mut self.appearance.light_height, 80.0..=600.0).text("光源高度").fixed_decimals(0)).changed();
            *changed |= ui.add(egui::Slider::new(&mut self.appearance.light_intensity, 0.0..=2.0).text("光照强度").fixed_decimals(2)).changed();
            *changed |= ui.add(egui::Slider::new(&mut self.appearance.roughness, 0.1..=0.7).text("表面粗糙度").fixed_decimals(2)).changed();
            if small_button(ui, "恢复光照默认").clicked() {
                let defaults = visuals::AppearanceSettings::default();
                self.appearance.light_radius = defaults.light_radius;
                self.appearance.light_height = defaults.light_height;
                self.appearance.light_intensity = defaults.light_intensity;
                self.appearance.roughness = defaults.roughness;
                *changed = true;
            }
        });
        ui.add_space(8.0);
        subtle_divider(ui);
        ui.add_space(6.0);
        ui.horizontal_wrapped(|ui| {
            ui.label(RichText::new("界面缩放").size(12.5).strong().color(p.secondary));
            for (label, zoom) in [("85%", 0.85), ("100%", 1.0), ("125%", 1.25), ("150%", 1.5)] {
                let active = (ui.ctx().zoom_factor() - zoom).abs() < 0.01;
                if selectable_chip(ui, label, active).clicked() {
                    ui.ctx().set_zoom_factor(zoom);
                    ui.ctx().send_viewport_cmd(egui::ViewportCommand::MinInnerSize(egui::vec2(700.0, 500.0) / zoom));
                    self.appearance.zoom = zoom;
                    *changed = true;
                }
            }
        });
    }

    fn pointer_controls(&mut self, ui: &mut Ui, changed: &mut bool) {
        let p = visuals::palette(ui);
        *changed |= appearance_range(ui, "panorama-follow", "全景跟随", &mut self.appearance.parallax,
            0.0..=0.05, 0.001, 3, self.motion);
        ui.label(RichText::new(if self.motion { "0 为关闭；增大数值后，在窗口内移动鼠标查看壁纸跟随。" }
            else { "开启下方“界面动效”后可调节全景跟随。" }).size(11.0).color(p.muted));
        ui.add_space(4.0);
        *changed |= appearance_range(ui, "pointer-light-radius", "光照范围", &mut self.appearance.light_radius,
            1.0..=150.0, 1.0, 0, self.soft_effects && self.materials.supports_glass());
        ui.label(RichText::new("控制柔光和亮边的范围（1–150）；移入玻璃区域实时响应，离窗自动隐藏。").size(11.0).color(p.muted));
    }

    fn source_card(&mut self, ui: &mut Ui, height: f32) {
        let p = visuals::palette(ui);
        let enabled = !self.busy() && !self.dialog_busy;
        card(self.soft_effects).margin(Margin::same(16)).height(height).show(ui, |ui| {
            let header_id = ui.make_persistent_id("runtime-options");
            self.advanced_open = egui::collapsing_header::CollapsingState::load_with_default_open(
                ui.ctx(),
                header_id,
                self.advanced_open,
            )
            .is_open();
            ui.style_mut().spacing.scroll.floating = true;
            ui.style_mut().spacing.scroll.bar_width = 5.0;
            ui.style_mut().spacing.scroll.floating_width = 5.0;
            ui.style_mut().spacing.scroll.bar_inner_margin = 2.0;
            ui.style_mut().spacing.scroll.bar_outer_margin = 1.0;
            egui::ScrollArea::vertical()
                .id_salt("source-scroll")
                .scroll_bar_visibility(egui::scroll_area::ScrollBarVisibility::VisibleWhenNeeded)
                .max_height(ui.available_height())
                .auto_shrink([false, false])
                .show(ui, |ui| {
                    let right_inset = if self.advanced_open { 10.0 } else { 0.0 };
                    let content_width = (ui.available_width() - right_inset).max(60.0);
                    ui.set_min_width(content_width);
                    ui.set_max_width(content_width);
                    let start_y = ui.cursor().top();
                    let field_gap = if self.advanced_open { 6.0 } else { 9.0 };
                    ui.spacing_mut().item_spacing.y = 4.0;
                    visuals::fixed_row(ui, 26.0, |ui| {
                        ui.label(icon_text('\u{e256}', 18.5, p.accent));
                        ui.add_space(2.0);
                        ui.label(RichText::new("输入与输出").size(15.5).strong().color(p.text));
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            tonal_chip(ui, "已解包目录");
                        });
                    });
                    ui.add_space(if self.advanced_open { 6.0 } else { 8.0 });
                    let response = path_field(ui, "一加 ColorOS17", "vendor / odm 的硬件基础", &mut self.config.base, enabled);
                    if response.browse { self.pick_directory(DirectoryField::Base); }
                    if response.edited { self.space = None; self.security_patch.clear_job_report(); }
                    ui.add_space(field_gap);
                    let response = path_field(ui, "小米 HyperOS 4", "system / system_ext / product 的系统基础", &mut self.config.donor, enabled);
                    if response.browse { self.pick_directory(DirectoryField::Donor); }
                    if response.edited { self.space = None; self.security_patch.clear_job_report(); }
                    ui.add_space(field_gap);
                    let response = path_field(ui, "镜像输出目录", "保存五个 IMG 和本次运行记录", &mut self.config.out, enabled);
                    if response.browse { self.pick_directory(DirectoryField::Output); }
                    if response.edited {
                        self.space = None;
                        self.security_patch.clear_job_report();
                        self.resume_available = false;
                        if self.state == TaskState::Idle { self.log_source = Path::new(&self.config.out).join("terminal.log"); }
                    }
                    if response.lost_focus { self.refresh_resume(); }
                    ui.add_space(if self.advanced_open { 5.0 } else { 8.0 });
                    ui.label(RichText::new("选择文件夹，保留原有分区目录结构。").size(10.5).color(p.muted));
                    let used = ui.cursor().top() - start_y;
                    if !self.advanced_open { ui.add_space((height - 32.0 - used - 108.0).max(6.0)); }
                    else { ui.add_space(6.0); }
                    subtle_divider(ui);
                    ui.add_space(if self.advanced_open { 6.0 } else { 8.0 });
                    self.resources_card(ui);
                });
        });
    }

    fn resources_card(&mut self, ui: &mut Ui) {
        let p = visuals::palette(ui);
        let enabled = !self.busy() && !self.dialog_busy;
        visuals::fixed_row(ui, 26.0, |ui| {
            ui.label(icon_text('\u{e610}', 17.5, p.secondary));
            ui.add_space(2.0);
            ui.label(RichText::new("运行资源").size(14.0).strong().color(p.text));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                let gib = self.config.memory_mb as f32 / 1024.0;
                let mem_text = if (gib - gib.round()).abs() < 0.05 {
                    format!("{:.0} GiB", gib)
                } else {
                    format!("{:.1} GiB", gib)
                };
                let summary = format!("{} 核 · {}", self.config.cpus, mem_text);
                accent_summary_chip(ui, &summary);
            });
        });
        ui.add_space(3.0);
        ui.label(RichText::new(if self.config.keep_work { "构建成功后保留本次中间文件" } else { "构建成功后自动回收本次临时文件" }).size(11.0).color(p.secondary));
        ui.add_space(3.0);
        let response = egui::CollapsingHeader::new(RichText::new("高级设置").size(12.0).color(p.secondary))
            .id_salt("runtime-options")
            .show(ui, |ui| {
                ui.add_space(6.0);
                ui.add_enabled_ui(enabled, |ui| {
                    let mut open_sp_picker = false;
                    egui::Grid::new("runtime-grid").num_columns(2).spacing([14.0, 6.0]).show(ui, |ui| {
                        ui.label(RichText::new("内存").size(12.0).color(p.secondary));
                        ui.add(egui::DragValue::new(&mut self.config.memory_mb).range(2_048..=65_536).speed(256).suffix(" MB"));
                        ui.end_row();
                        ui.label(RichText::new("CPU 核心").size(12.0).color(p.secondary));
                        ui.add(egui::DragValue::new(&mut self.config.cpus).range(1..=64));
                        ui.end_row();
                        ui.label(RichText::new("加速方式").size(12.0).color(p.secondary));
                        egui::ComboBox::from_id_salt("accelerator").selected_text(accelerator_label(&self.config.accelerator)).width(156.0).show_ui(ui, |ui| {
                            for (value, label) in [("auto", "Windows 原生直通"), ("native", "原生直通锁定")] {
                                ui.selectable_value(&mut self.config.accelerator, value.to_owned(), label);
                            }
                        });
                        ui.end_row();
                        ui.label(RichText::new("安全补丁").size(12.0).color(p.secondary));
                        ui.horizontal_wrapped(|ui| {
                            ui.spacing_mut().item_spacing.x = 6.0;
                            if let Some(custom_date) = self.config.security_patch_date.clone() {
                                if accent_pill_button(ui, &custom_date)
                                    .on_hover_text("点击打开日历修改三分区自定义安全补丁日期")
                                    .clicked()
                                {
                                    open_sp_picker = true;
                                }
                                if small_button(ui, "默认")
                                    .on_hover_text("恢复默认模式（自动取三分区最大安全补丁日期）")
                                    .clicked()
                                {
                                    self.config.security_patch_date = None;
                                    self.security_patch.clear_job_report();
                                }
                            } else {
                                if small_button(ui, "默认取最大")
                                    .on_hover_text("当前自动取 system / product / vendor 最大日期 · 点击切换或打开日历")
                                    .clicked()
                                {
                                    open_sp_picker = true;
                                }
                                if accent_pill_button(ui, "自定义…")
                                    .on_hover_text("打开日历组件指定三分区统一安全补丁日期（如 2026-12-01）")
                                    .clicked()
                                {
                                    open_sp_picker = true;
                                }
                            }
                        });
                        ui.end_row();
                    });
                    if open_sp_picker {
                        self.open_security_patch_picker();
                    }
                    ui.add_space(8.0);
                    let response = path_field(ui, "共享缓存目录", "运行环境可供后续任务复用", &mut self.config.cache, true);
                    if response.browse { self.pick_directory(DirectoryField::Cache); }
                    if response.edited { self.space = None; }
                    ui.add_space(6.0);
                    ui.checkbox(&mut self.config.keep_work, "保留中间文件").on_hover_text("成功后保留本次工作文件；失败时由引擎保留可恢复现场。");
                    ui.add_space(6.0);
                });
            });
        self.advanced_open = response.body_response.is_some();
    }

    fn pipeline_card(&mut self, ui: &mut Ui, compact: bool, height: f32) {
        let p = visuals::palette(ui);
        let v_pad = if height < 88.0 { 10 } else { 12 };
        card(self.soft_effects).margin(Margin::symmetric(16, v_pad)).height(height).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            visuals::fixed_row(ui, 26.0, |ui| {
                ui.label(icon_text('\u{e6a2}', 18.0, p.accent));
                ui.add_space(2.0);
                ui.label(RichText::new("构建状态").size(15.0).strong().color(p.text));
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    status_badge(ui, self.state_label(), visuals::adapt_color(ui, self.state.color()), self.state == TaskState::Idle);
                    ui.add_space(10.0);
                    ui.label(RichText::new(format_duration(self.elapsed())).monospace().size(11.5).color(p.muted));
                });
            });
            ui.add_space(3.0);
            let title = if self.state == TaskState::Idle { "选择目录后，即可开始构建".to_owned() }
                else if self.state == TaskState::Cancelling { "等待当前操作安全退出".to_owned() }
                else if self.state.active() { if self.phase.is_empty() { format!("正在启动{}", self.operation_label()) } else { phase_title(&self.phase) } }
                else { match self.state {
                    TaskState::Succeeded if self.image_build_complete => "五个分区镜像已生成".into(),
                    TaskState::Succeeded => format!("{}已完成", self.operation_label()),
                    TaskState::Cancelled => "当前任务已取消，运行记录已保留".into(),
                    TaskState::Failed => "任务需要处理后继续".into(),
                    _ => "准备开始".into(),
                }};
            visuals::fixed_row(ui, 26.0, |ui| {
                if self.busy() { ui.add(egui::Spinner::new().size(13.0).color(visuals::adapt_color(ui, self.state.color()))); }
                ui.add(egui::Label::new(RichText::new(title).size(12.5).color(if self.state == TaskState::Idle { p.secondary } else { visuals::adapt_color(ui, self.state.color()) })).truncate())
                    .on_hover_text(if self.result_message.is_empty() { &self.phase } else { &self.result_message });
                if self.state == TaskState::Failed && !self.result_message.is_empty() && small_button(ui, "复制原因").clicked() {
                    ui.ctx().copy_text(self.result_message.clone());
                    self.notice("失败原因已复制", p.accent);
                }
                if compact {
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if small_button(ui, if self.expanded_stages { "收起阶段" } else { "六个阶段" }).clicked() { self.expanded_stages = !self.expanded_stages; }
                    });
                }
            });
            if !compact || self.expanded_stages {
                ui.add_space(5.0);
                let gap = 8.0;
                let width = (ui.available_width() - gap * 2.0) / 3.0;
                for row in 0..2 {
                    visuals::fixed_row(ui, 32.0, |ui| {
                        ui.spacing_mut().item_spacing.x = gap;
                        for column in 0..3 {
                            let index = row * 3 + column;
                            let current = self.current_stage == Some(index);
                            let completed = self.image_build_complete && self.reached[index];
                            let active = current && self.state.active();
                            let (label, color) = if completed { ("完成", p.good) }
                                else if active { (if self.state == TaskState::Cancelling { "停止中" } else { "进行中" }, p.accent) }
                                else if current && matches!(self.state, TaskState::Failed | TaskState::Cancelled) { ("已停止", p.warning) }
                                else if self.reached[index] { ("已到达", p.secondary) } else { ("等待", p.muted) };
                            stage_tile(ui, index, label, color, active, completed, width);
                        }
                    });
                    if row == 0 { ui.add_space(5.0); }
                }
            }
        });
    }

    fn output_card(&mut self, ui: &mut Ui, height: f32) {
        let p = visuals::palette(ui);
        let tight = height < 104.0;
        card(self.soft_effects).margin(Margin::symmetric(16, if tight { 10 } else { 13 })).height(height).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            let figures = self.space.map(|space| [space.used, space.remaining, space.reclaimable]);
            let top_h = if tight { 40.0 } else { 42.0 };
            let (row, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), top_h), Sense::hover());
            let utility_width = 114.0;
            let width = (row.width() - utility_width - 16.0) / 3.0;
            for (index, label) in ["已占用", "预计还需", "可回收"].into_iter().enumerate() {
                let rect = egui::Rect::from_min_size(row.min + egui::vec2(index as f32 * width, 0.0), Vec2::new(width - 8.0, top_h));
                let mut column = visuals::child_at(ui, rect, Layout::top_down(Align::Min), ("space-figure", index));
                column.spacing_mut().item_spacing.y = 2.0;
                column.label(RichText::new(label).size(10.5).color(p.muted));
                let value_text = if let Some(vals) = figures {
                    RichText::new(format_bytes(vals[index]))
                        .monospace()
                        .size(if tight { 15.5 } else { 17.0 })
                        .strong()
                        .color(if index == 2 { p.good } else { p.text })
                } else {
                    RichText::new("待估算")
                        .size(if tight { 13.5 } else { 15.0 })
                        .color(p.muted)
                };
                column.add(egui::Label::new(value_text).truncate())
                    .on_hover_text(if figures.is_some() { "根据真实输入与运行中的占用更新。" } else { "点击估算空间读取当前所选目录。" });
            }
            let utility_rect = egui::Rect::from_min_size(egui::pos2(row.right() - utility_width, row.top()), Vec2::new(utility_width, top_h));
            let mut utility = visuals::layout_child_at(ui, utility_rect, Layout::top_down(Align::Max), "output-open");
            utility.spacing_mut().item_spacing.y = 2.0;
            if small_button(&mut utility, "打开输出目录").clicked() {
                let output = if self.artifact_output.is_empty() { &self.config.out } else { &self.artifact_output };
                if let Err(error) = reveal_directory(Path::new(output)) { self.notice(error, p.error); }
            }
            utility.label(RichText::new(format!("{} / 5 IMG", self.image_count())).monospace().size(10.0).color(p.muted));
            ui.add_space(if tight { 4.0 } else { 6.0 });
            subtle_divider(ui);
            ui.add_space(if tight { 5.0 } else { 7.0 });
            let gap = 7.0;
            let width = (ui.available_width() - gap * 4.0) / 5.0;
            let mut copied = None;
            visuals::fixed_row(ui, 24.0, |ui| {
                ui.spacing_mut().item_spacing.x = gap;
                for name in IMAGES {
                    let artifact = self.image(name);
                    if artifact_tile(ui, name, artifact, width).clicked() {
                        if let Some(artifact) = artifact { copied = Some(artifact.path.clone()); }
                    }
                }
            });
            if let Some(path) = copied { ui.ctx().copy_text(path); self.notice("镜像路径已复制", p.accent); }
        });
    }

    fn logs_card(&mut self, ui: &mut Ui, height: f32) {
        let p = visuals::palette(ui);
        if height < 175.0 {
            let v_pad = ((height - 26.0) * 0.5).clamp(6.0, 12.0) as i8;
            card(self.soft_effects).margin(Margin::symmetric(16, v_pad)).height(height).show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = 0.0;
                visuals::fixed_row(ui, 26.0, |ui| {
                    ui.label(icon_text('\u{eae8}', 17.5, p.secondary));
                    ui.add_space(2.0);
                    ui.label(RichText::new("运行日志").size(14.0).strong().color(p.text));
                    ui.add_space(4.0);
                    tonal_chip(ui, &format!("{} 行", self.log_sequence));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if small_button(ui, "查看").clicked() { self.compact_logs = true; self.compact_settings = false; }
                    });
                });
                if ui.available_height() >= 18.0 {
                    ui.add_space(4.0);
                    ui.add(egui::Label::new(RichText::new(self.logs.back().map(|line| line.text.as_str()).unwrap_or("任务开始后，日志将在这里更新")).size(11.0).color(p.secondary)).truncate());
                }
            });
            return;
        }
        card(self.soft_effects).margin(Margin::symmetric(16, 13)).height(height).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            visuals::fixed_row(ui, 26.0, |ui| {
                ui.label(icon_text('\u{eae8}', 18.0, p.secondary));
                ui.add_space(2.0);
                ui.label(RichText::new("运行日志").size(15.0).strong().color(p.text));
                ui.add_space(4.0);
                tonal_chip(ui, &format!("{} 行", self.log_sequence));
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if small_button(ui, if self.logs_open { "收起" } else { "展开" }).clicked() { self.logs_open = !self.logs_open; }
                });
            });
            if !self.logs_open {
                if let Some(line) = self.logs.back() {
                    ui.add_space(8.0);
                    ui.add(egui::Label::new(RichText::new(&line.text).monospace().size(11.0).color(p.secondary)).truncate());
                }
                return;
            }
            ui.add_space(6.0);
            let mut copy = false;
            let mut export = false;
            let search_width = (ui.available_width() - 378.0).clamp(100.0, 240.0);
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().item_spacing = Vec2::new(7.0, 4.0);
                ui.add_sized(
                    Vec2::new(search_width, 26.0),
                    egui::TextEdit::singleline(&mut self.log_search)
                        .hint_text("搜索日志…")
                        .font(FontId::proportional(11.5))
                        .margin(Vec2::new(9.0, 5.0)),
                );
                egui::ComboBox::from_id_salt("log-filter").selected_text(self.log_filter.label()).width(102.0).show_ui(ui, |ui| {
                    for filter in [LogFilter::All, LogFilter::Warnings, LogFilter::Errors] { ui.selectable_value(&mut self.log_filter, filter, filter.label()); }
                });
                ui.checkbox(&mut self.follow_logs, RichText::new("跟随").size(11.0).color(p.secondary));
                copy = small_button(ui, "复制").on_hover_text("复制当前搜索与筛选后的日志").clicked();
                export = ui.add_enabled(!self.dialog_busy, small_button_widget(ui, "导出")).on_hover_text("导出完整 terminal.log").clicked();
            });
            ui.add_space(6.0);
            let query = self.log_search.to_lowercase();
            let filtered: Vec<usize> = self.logs.iter().enumerate().filter(|(_, line)| self.log_filter.matches(line.level) && line.search.contains(&query)).map(|(index, _)| index).collect();
            if copy {
                ui.ctx().copy_text(filtered.iter().map(|index| self.logs[*index].text.as_str()).collect::<Vec<_>>().join("\n"));
                self.notice(format!("已复制 {} 行显示日志", filtered.len()), p.accent);
            }
            if export { self.export_log(); }
            let surface_height = (ui.available_height() - 21.0).max(28.0);
            let (surface, surface_response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), surface_height), Sense::hover());
            ui.painter().rect(surface, 12.0, visuals::surface_overlay(ui, p.field), Stroke::new(0.75, p.border.gamma_multiply(0.65)), egui::StrokeKind::Inside);
            let inner = surface.shrink2(Vec2::new(10.0, 8.0));
            let log_height = inner.height();
            let mut log_ui = visuals::child_at(ui, inner, Layout::top_down(Align::Min), surface_response.id);
            { let ui = &mut log_ui;
                if self.logs.is_empty() || filtered.is_empty() {
                    ui.painter().text(inner.center(), egui::Align2::CENTER_CENTER,
                        if self.logs.is_empty() { "任务开始后，日志将在这里更新" } else { "没有匹配的日志" }, FontId::proportional(12.0), p.muted);
                } else {
                    ui.spacing_mut().item_spacing.y = 2.0;
                    ui.spacing_mut().interact_size.y = 16.0;
                    egui::ScrollArea::both().id_salt("virtual-log").max_height(log_height).min_scrolled_height(log_height).auto_shrink([false, false]).stick_to_bottom(self.follow_logs).show_rows(ui, 17.0, filtered.len(), |ui, rows| {
                        for row in rows {
                            let line = &self.logs[filtered[row]];
                            let color = match line.level { LogLevel::Info => p.secondary, LogLevel::Warning => p.warning, LogLevel::Error => p.error };
                            ui.horizontal(|ui| {
                                ui.label(RichText::new(format!("{:05}", line.sequence)).monospace().size(10.0).color(p.muted));
                                ui.add_space(4.0);
                                ui.add(egui::Label::new(RichText::new(&line.text).monospace().size(11.0).color(color)).wrap_mode(egui::TextWrapMode::Extend).selectable(false));
                            });
                        }
                    });
                }
            }
            ui.add_space(6.0);
            visuals::fixed_row(ui, 15.0, |ui| {
                ui.label(RichText::new(format!("显示 {} 行  ·  最近 {} 行", filtered.len(), self.logs.len())).monospace().size(10.0).color(p.muted)).on_hover_text(format!("显示上限 {} 行 / 16 MiB，完整内容保存在日志文件中。", LOG_LIMIT));
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    ui.label(RichText::new("terminal.log").monospace().size(10.0).color(p.muted)).on_hover_text(self.log_source.display().to_string());
                });
            });
        });
    }

    pub(super) fn action_bar(&mut self, root: &mut Ui) {
        let p = visuals::palette(root);
        let dark = root.visuals().dark_mode;
        let ctx = root.ctx().clone();
        egui::Panel::bottom("actions").show_separator_line(false)
            .frame(egui::Frame::new()
                .fill(Color32::from_rgba_unmultiplied(p.card.r(), p.card.g(), p.card.b(), if dark { 224 } else { 232 }))
                .stroke(Stroke::new(0.7, p.border.gamma_multiply(0.45)))
                .inner_margin(Margin::symmetric(20, 9)))
            .show(root, |ui| {
                ui.add_enabled_ui(!self.close_dialog, |ui| {
                    if ui.available_width() < 660.0 {
                        self.action_status(ui);
                        ui.add_space(6.0);
                        ui.horizontal_wrapped(|ui| { self.action_controls(ui, &ctx, false); });
                    } else {
                        let controls = if self.busy() { 378.0 } else { 496.0 };
                        let (row, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 42.0), Sense::hover());
                        let status_rect = egui::Rect::from_min_max(row.min, egui::pos2(row.right() - controls - 12.0, row.bottom()));
                        let mut status = visuals::child_at(ui, status_rect, Layout::left_to_right(Align::Center), "footer-status");
                        self.action_status(&mut status);
                        let controls_rect = egui::Rect::from_min_size(egui::pos2(row.right() - controls, row.top()), Vec2::new(controls, 42.0));
                        let mut buttons = visuals::layout_child_at(ui, controls_rect, Layout::right_to_left(Align::Center), "footer-controls");
                        self.action_controls(&mut buttons, &ctx, true);
                    }
                });
            });
    }

    fn action_status(&self, ui: &mut Ui) {
        let p = visuals::palette(ui);
        ui.horizontal(|ui| {
            let status_color = self.notice.as_ref().map(|notice| notice.tone.color(p)).unwrap_or_else(|| visuals::adapt_color(ui, self.state.color()));
            let (dot, _) = ui.allocate_exact_size(Vec2::splat(10.0), Sense::hover());
            ui.painter().circle_filled(dot.center(), 3.4, status_color);
            if self.busy() {
                ui.painter().circle_stroke(dot.center(), 5.2, Stroke::new(0.8, status_color.gamma_multiply(0.45)));
            }
            ui.add_space(4.0);
            let text = self.notice.as_ref().map(|notice| notice.text.as_str()).unwrap_or_else(|| {
                if self.state == TaskState::Cancelling { "等待任务安全退出" }
                else if self.busy() { "构建进行中" }
                else if self.resume_available { "发现可恢复任务" } else { "准备开始" }
            });
            let color = self.notice.as_ref().map(|notice| notice.tone.color(p)).unwrap_or(p.secondary);
            ui.add(egui::Label::new(RichText::new(text).size(12.0).color(color)).truncate()).on_hover_text(text);
        });
    }

    fn action_controls(&mut self, ui: &mut Ui, ctx: &egui::Context, reverse: bool) {
        let busy = self.busy();
        if !reverse {
            if ui.add_enabled(!busy && !self.dialog_busy, action_button("估算空间", 104.0, false, false)).clicked() { self.start(Operation::Estimate, ctx); }
            if ui.add_enabled(!busy && !self.dialog_busy, action_button("环境诊断", 104.0, false, false)).clicked() { self.start(Operation::Diagnose, ctx); }
            if !busy && ui.add_enabled(self.resume_available && !self.dialog_busy, action_button(self.resume_label(), 108.0, false, false)).clicked() { self.start(Operation::Resume, ctx); }
        }
        if busy {
            if ui.add_enabled(self.state == TaskState::Running, action_button("取消任务", 146.0, false, true)).clicked() { self.request_cancel(); }
        } else {
            if ui.add_enabled(!self.dialog_busy, action_button("开始构建", 150.0, true, false)).clicked() { self.start(Operation::Build, ctx); }
            if reverse && ui.add_enabled(self.resume_available && !self.dialog_busy, action_button(self.resume_label(), 108.0, false, false)).on_hover_text("使用输出目录中的任务记录继续执行。").clicked() { self.start(Operation::Resume, ctx); }
        }
        if reverse && ui.add_enabled(!busy && !self.dialog_busy, action_button("环境诊断", 104.0, false, false)).clicked() { self.start(Operation::Diagnose, ctx); }
        if reverse && ui.add_enabled(!busy && !self.dialog_busy, action_button("估算空间", 104.0, false, false)).clicked() { self.start(Operation::Estimate, ctx); }
    }

    fn resume_label(&self) -> &'static str {
        if self.resume_available && !resume_builds_images(Path::new(&self.config.out)) { "继续诊断" } else { "继续构建" }
    }

    fn close_protection(&mut self, ctx: &egui::Context) {
        let p = visuals::context_palette(ctx);
        if self.close_dialog {
            if !self.busy() { self.close_dialog = false; return; }
            egui::Window::new("任务仍在运行").id(egui::Id::unique("confirm-close")).collapsible(false).resizable(false).anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO).default_width(390.0).frame(visuals::opaque_pane(ctx, Margin::same(22))).show(ctx, |ui| {
                ui.label(RichText::new("关闭前需要停止当前任务。").size(15.0).strong().color(p.text));
                ui.add_space(8.0);
                ui.label(RichText::new("取消后保留运行记录，之后可以继续执行。").size(12.0).color(p.secondary));
                ui.add_space(18.0);
                ui.horizontal(|ui| {
                    if ui.add(action_button("继续等待", 150.0, true, false)).clicked() { self.close_dialog = false; }
                    if ui.add(action_button("取消并关闭", 150.0, false, true)).clicked() { self.close_dialog = false; self.close_after_task = true; self.request_cancel(); }
                });
            });
        }
        if self.close_after_task && !self.busy() { self.allow_close = true; ctx.send_viewport_cmd(egui::ViewportCommand::Close); }
    }

    pub(super) fn workspace(&mut self, ui: &mut Ui) {
        ui.spacing_mut().item_spacing.y = 0.0;
        let available = ui.available_width();
        let compact = ui.available_height() < 570.0;
        if available >= 650.0 || ui.available_height() >= 285.0 {
            self.header(ui, compact);
            ui.add_space(if compact { 10.0 } else { 14.0 });
        } // At extreme zoom the native title bar still identifies the app; keep the table in view.
        let height = ui.available_height().max(120.0);
        let (body, _) = ui.allocate_exact_size(Vec2::new(available, height), Sense::hover());
        if available >= 940.0 {
            let left = if available < 1_100.0 { 324.0 } else { 364.0 };
            let gap = 18.0;
            let right = available - left - gap;
            let left_rect = egui::Rect::from_min_size(body.min, Vec2::new(left, height));
            let mut source = visuals::layout_child_at(ui, left_rect, Layout::top_down(Align::Min), "source-column");
            self.source_card(&mut source, height);
            let right_rect = egui::Rect::from_min_size(egui::pos2(left + gap, 0.0) + body.min.to_vec2(), Vec2::new(right, height));
            let mut monitor = visuals::layout_child_at(ui, right_rect, Layout::top_down(Align::Min), "monitor-column");
            self.monitor_cards(&mut monitor, height);
        } else {
            let mut compact_ui = visuals::layout_child_at(ui, body, Layout::top_down(Align::Min), "compact-workspace");
            let ui = &mut compact_ui;
            let mut tab: u8 = if self.compact_settings { 2 } else if self.compact_logs { 1 } else { 0 };
            visuals::fixed_row(ui, SEGMENTED_ROW_HEIGHT, |ui| {
                if segmented_pills(ui, "compact-nav-tabs", &[(0u8, "任务监视"), (1u8, "运行日志"), (2u8, "输入与设置")], &mut tab) {
                    self.compact_settings = tab == 2;
                    self.compact_logs = tab == 1;
                }
            });
            ui.add_space(8.0);
            let height = ui.available_height();
            if self.compact_settings { self.source_card(ui, height); }
            else if self.compact_logs { self.logs_card(ui, height); }
            else { self.monitor_cards(ui, height); }
        }
    }

    fn monitor_cards(&mut self, ui: &mut Ui, height: f32) {
        ui.spacing_mut().item_spacing.y = 0.0;
        if ui.available_width() < 650.0 {
            let outer_clip = ui.clip_rect();
            egui::ScrollArea::vertical().id_salt("narrow-monitor").auto_shrink([false, false])
                .max_height(height).show(ui, |ui| {
                    let scroll_clip = ui.clip_rect();
                    ui.set_clip_rect(egui::Rect::from_min_max(
                        egui::pos2(outer_clip.left(), scroll_clip.top()),
                        egui::pos2(outer_clip.right(), scroll_clip.bottom()),
                    ));
                    self.security_patch_card(ui, 96.0);
                    ui.add_space(8.0);
                    self.pipeline_card(ui, true, if self.expanded_stages { 154.0 } else { 88.0 });
                    ui.add_space(8.0);
                    self.output_card(ui, 96.0);
                    ui.add_space(8.0);
                    self.logs_card(ui, 120.0);
                });
            return;
        }
        let compact = height < 480.0;
        let tight = height < 290.0;
        let gap = if tight { 8.0 } else { 12.0 };
        let output_height = if tight { 96.0 } else { 110.0 };
        let min_logs = if tight { 42.0 } else { 52.0 };
        let desired_stage = if compact && !self.expanded_stages {
            if tight { 80.0_f32 } else { 88.0_f32 }
        } else {
            154.0_f32
        };
        // Guarantee stage + gap + output + gap + logs never exceeds `height`,
        // preventing bottom rounded-corner clipping at 150% zoom (`880x493`).
        let max_stage = (height - gap * 2.0 - output_height - min_logs).max(78.0);
        let stage_height = desired_stage.min(max_stage);
        self.pipeline_card(ui, compact, stage_height);
        ui.add_space(gap);
        let row_width = ui.available_width();
        let table_width = 226.0;
        let (row, _) = ui.allocate_exact_size(Vec2::new(row_width, output_height), Sense::hover());
        let split = row.right() - table_width;
        let output_rect = egui::Rect::from_min_max(row.min, egui::pos2(split - gap, row.bottom()));
        let table_rect = egui::Rect::from_min_max(egui::pos2(split, row.top()), row.max);
        let mut output = visuals::layout_child_at(ui, output_rect, Layout::top_down(Align::Min), "output-column");
        self.output_card(&mut output, output_height);
        let mut dates = visuals::layout_child_at(ui, table_rect, Layout::top_down(Align::Min), "security-column");
        self.security_patch_card(&mut dates, output_height);
        ui.add_space(gap);
        let remaining = (height - stage_height - output_height - gap * 2.0).max(36.0);
        self.logs_card(ui, remaining);
    }

    fn capture_frame(&mut self, ctx: &egui::Context) {
        let state = match (self.state, self.operation) {
            (TaskState::Idle, _) => "idle",
            (TaskState::Running, Some(Operation::Diagnose)) => "running-diagnose",
            (TaskState::Running, Some(Operation::Estimate)) => "running-estimate",
            (TaskState::Running, Some(Operation::Resume)) if !self.expects_images => "running-resume-diagnose",
            (TaskState::Running, _) => "running-build",
            (TaskState::Cancelling, _) => "cancelling",
            (TaskState::Succeeded, _) if self.image_build_complete => "images-complete",
            (TaskState::Succeeded, _) => "operation-complete",
            (TaskState::Failed, _) => "failed",
            (TaskState::Cancelled, _) => "cancelled",
        };
        self.capture.update(ctx, state, serde_json::json!({
            "renderer": self.materials.renderer,
            "glass": self.soft_effects && self.materials.supports_glass(),
            "motion": self.motion,
            "background": self.active_background,
            "background_label": self.background_label,
            "background_revision": self.materials.revision,
            "theme": if self.active_dark { "dark" } else { "light" },
            "theme_preference": self.appearance.theme,
            "theme_preset": self.active_preset,
            "crop": self.appearance.scene(self.active_dark).crop,
            "appearance_open": self.appearance_open,
            "appearance": self.appearance,
            "media": self.video.as_ref().map(|video| video.status()),
            "frames_uploaded": self.materials.frames_uploaded,
            "phase": self.phase,
            "log_rows_received": self.log_sequence,
            "log_rows_retained": self.logs.len(),
            "images_received": self.image_count(),
            "expects_images": self.expects_images,
            "advanced_open": self.advanced_open,
            "close_dialog": self.close_dialog,
            "base": self.config.base,
            "donor": self.config.donor,
            "output": self.config.out,
            "cache": self.config.cache,
        }));
    }
}

impl eframe::App for PortApp {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.poll_engine(ctx);
        self.poll_ui(ctx);
        self.sync_appearance(ctx);
        self.poll_video(ctx);
        if ctx.input(|input| input.viewport().close_requested()) && self.busy() && !self.allow_close {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            self.close_dialog = true;
        }
        if self.close_after_task && !self.busy() { self.allow_close = true; ctx.send_viewport_cmd(egui::ViewportCommand::Close); }
        if self.smoke_deadline.is_some_and(|deadline| Instant::now() >= deadline) && !self.busy() && !self.dialog_busy && !self.capture.pending() {
            self.allow_close = true;
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        }
        if self.busy() { ctx.request_repaint_after(Duration::from_millis(80)); }
        else if self.smoke_deadline.is_some() || self.notice.is_some() || self.dialog_busy || self.background_busy || self.appearance_save_at.is_some() || self.capture.enabled() { ctx.request_repaint_after(Duration::from_millis(200)); }
    }

    fn ui(&mut self, root: &mut Ui, _frame: &mut eframe::Frame) {
        let ctx = root.ctx().clone();
        self.sync_appearance(&ctx);
        self.materials.prepare(root, &self.appearance);
        self.title_bar(root);
        self.action_bar(root);
        egui::CentralPanel::default().frame(egui::Frame::new().inner_margin(Margin::symmetric(20, 14))).show(root, |ui| {
            ui.add_enabled_ui(!self.close_dialog, |ui| { self.workspace(ui); });
        });
        self.close_protection(&ctx);
        if !self.close_dialog {
            self.appearance_panel(&ctx);
            self.security_patch_modal(&ctx);
        }
        self.capture_frame(&ctx);
    }

    fn clear_color(&self, style: &egui::Visuals) -> [f32; 4] { visuals::Palette::for_preset(self.active_preset, style.dark_mode).background.to_normalized_gamma_f32() }

    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        if self.appearance_save_at.is_some() { self.save_appearance(); }
        if let Some(mut video) = self.video.take() { video.close(); }
    }
}
