//! Security-patch dates reported by the current job, source-prop preview, and custom date calendar picker.
use super::*;

pub(super) struct PatchDates {
    reported: Option<[[Option<String>; 2]; 3]>,
    preview_key: Option<(String, String)>,
    preview_before: [Option<String>; 3],
    pub(super) picker_open: bool,
    pub(super) view_year: u32,
    pub(super) view_month: u32,
    pub(super) input_text: String,
}

impl Default for PatchDates {
    fn default() -> Self {
        let (year, month, _) = current_local_ymd();
        Self {
            reported: None,
            preview_key: None,
            preview_before: [None, None, None],
            picker_open: std::env::var_os("OP13_UI_TEST_SECURITY_PATCH_PICKER").is_some(),
            view_year: year,
            view_month: month,
            input_text: format!("{year:04}-{month:02}-01"),
        }
    }
}

const PARTITIONS: [&str; 3] = ["system", "product", "vendor"];
const WEEKDAYS: [&str; 7] = ["一", "二", "三", "四", "五", "六", "日"];
const EMPTY: &str = "—";

fn current_local_ymd() -> (u32, u32, u32) {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
        + 8 * 3600;
    let z = (secs / 86400) as i64 + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u32;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = (y + i64::from(m <= 2)).clamp(2018, 2099) as u32;
    (year, m, d)
}

pub(super) fn weekday_mon0(year: u32, month: u32, day: u32) -> u32 {
    const T: [i32; 12] = [0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4];
    let mut y = year as i32;
    if month < 3 {
        y -= 1;
    }
    let sun0 = (y + y / 4 - y / 100 + y / 400 + T[(month - 1) as usize] + day as i32).rem_euclid(7) as u32;
    (sun0 + 6) % 7
}

fn shift_month(year: u32, month: u32, delta: i32) -> (u32, u32) {
    let total = (year as i32) * 12 + (month as i32 - 1) + delta;
    let clamped = total.clamp(2018 * 12, 2099 * 12 + 11);
    ((clamped / 12) as u32, (clamped % 12 + 1) as u32)
}

impl PatchDates {
    pub(super) fn clear_job_report(&mut self) {
        self.reported = None;
        self.preview_key = None;
    }

    pub(super) fn apply_report(&mut self, value: &serde_json::Value) {
        self.reported = Some(PARTITIONS.map(|partition| {
            ["before", "after"].map(|side| {
                value["partitions"][partition][side]
                    .as_str()
                    .filter(|s| !s.trim().is_empty())
                    .map(str::to_owned)
            })
        }));
    }

    fn refresh_preview(&mut self, base: &str, donor: &str) {
        let needs_update = self
            .preview_key
            .as_ref()
            .is_none_or(|(b, d)| b != base || d != donor);
        if needs_update {
            self.preview_before = engine::preview_source_patch_dates(base, donor);
            self.preview_key = Some((base.to_owned(), donor.to_owned()));
        }
    }

    fn resolved_cells<'a>(&'a self, custom_target: Option<&'a str>) -> [[(Option<&'a str>, bool); 2]; 3] {
        if let Some(reported) = &self.reported {
            return [0, 1, 2].map(|idx| {
                [
                    (reported[idx][0].as_deref(), false),
                    (reported[idx][1].as_deref(), custom_target.is_some()),
                ]
            });
        }
        let auto_max = if self.preview_before.iter().all(Option::is_some) {
            self.preview_before.iter().flatten().max().map(String::as_str)
        } else {
            None
        };
        let target = custom_target.or(auto_max);
        [0, 1, 2].map(|idx| {
            [
                (self.preview_before[idx].as_deref(), false),
                (target, custom_target.is_some()),
            ]
        })
    }
}

fn mini_mode_pill(ui: &mut Ui, label: &str, custom: bool, enabled: bool) -> egui::Response {
    let p = visuals::palette(ui);
    let dark = ui.visuals().dark_mode;
    let glass = visuals::glass_enabled(ui);
    let font = FontId::proportional(10.5);
    let galley = ui.painter().layout_no_wrap(label.to_owned(), font.clone(), p.text);
    let height = 18.0;
    let width = (galley.size().x + 14.0).ceil().max(38.0);
    let sense = if enabled { Sense::click() } else { Sense::hover() };
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, height), sense);
    let hover = ui.ctx().animate_bool_with_time(
        response.id.with("sp-mini-hover"),
        enabled && response.hovered(),
        ui.style().animation_time.min(0.14),
    );
    let fill = if custom {
        let base = p.tonal_fill(p.accent, dark, false);
        if hover > 0.0 {
            visuals::mix_color(base, p.accent, 0.14 * hover)
        } else {
            base
        }
    } else if hover > 0.0 {
        visuals::mix_color(p.card, p.accent, 0.10 * hover)
    } else {
        p.pill_fill(dark, glass)
    };
    let stroke = if custom {
        Stroke::new(0.8, p.tonal_stroke(p.accent, dark))
    } else if hover > 0.0 {
        Stroke::new(0.75, visuals::mix_color(p.border, p.accent, 0.55 * hover))
    } else {
        Stroke::new(0.65, p.border.gamma_multiply(0.6))
    };
    let fg = if !enabled {
        p.muted
    } else if custom {
        p.accent
    } else if hover > 0.0 {
        p.text
    } else {
        p.secondary
    };
    ui.painter().rect(rect, height * 0.5, fill, stroke, egui::StrokeKind::Inside);
    ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, label, font, fg);
    if enabled {
        response.on_hover_cursor(egui::CursorIcon::PointingHand)
    } else {
        response
    }
}

impl PortApp {
    pub(super) fn open_security_patch_picker(&mut self) {
        self.security_patch.refresh_preview(&self.config.base, &self.config.donor);
        if let Some(date) = &self.config.security_patch_date {
            if let Some((y, m, _)) = engine::parse_security_patch_date(date) {
                self.security_patch.view_year = y;
                self.security_patch.view_month = m;
                self.security_patch.input_text = date.clone();
            }
        } else if let Some(max_date) = self.security_patch.preview_before.iter().flatten().max() {
            if let Some((y, m, _)) = engine::parse_security_patch_date(max_date) {
                self.security_patch.view_year = y;
                self.security_patch.view_month = m;
                self.security_patch.input_text = max_date.clone();
            }
        } else if engine::parse_security_patch_date(&self.security_patch.input_text).is_none() {
            let (y, m, _) = current_local_ymd();
            self.security_patch.view_year = y;
            self.security_patch.view_month = m;
            self.security_patch.input_text = format!("{y:04}-{m:02}-01");
        }
        self.security_patch.picker_open = true;
    }

    fn set_custom_security_patch_date(&mut self, y: u32, m: u32, d: u32) {
        let max_d = engine::days_in_month(y, m).max(1);
        let day = d.clamp(1, max_d);
        let formatted = format!("{y:04}-{m:02}-{day:02}");
        self.security_patch.view_year = y;
        self.security_patch.view_month = m;
        self.security_patch.input_text = formatted.clone();
        if self.config.security_patch_date.as_deref() != Some(formatted.as_str()) {
            self.config.security_patch_date = Some(formatted);
            self.security_patch.reported = None;
        }
    }

    pub(super) fn security_patch_card(&mut self, ui: &mut Ui, height: f32) {
        self.security_patch.refresh_preview(&self.config.base, &self.config.donor);
        let p = visuals::palette(ui);
        let enabled = !self.busy() && !self.dialog_busy;
        let custom_target = self.config.security_patch_date.clone();
        let cells = self.security_patch.resolved_cells(custom_target.as_deref());
        let mut open_picker = false;
        card(self.soft_effects).margin(Margin::symmetric(12, 5)).height(height).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            visuals::fixed_row(ui, 20.0, |ui| {
                ui.label(RichText::new("安全补丁日期").size(13.5).strong().color(p.text));
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    let is_custom = custom_target.is_some();
                    let chip_text = if is_custom { "自定义" } else { "默认" };
                    let tip = match &custom_target {
                        Some(d) => format!("当前：自定义模式（三分区统一为 {d}）\n点击打开日历修改或恢复默认"),
                        None => "当前：默认模式（自动取三分区最大日期）\n点击切换为自定义日期并打开日历选择".to_owned(),
                    };
                    if mini_mode_pill(ui, chip_text, is_custom, enabled).on_hover_text(tip).clicked() {
                        open_picker = true;
                    }
                });
            });
            let row_height = ((height - 31.0) / 4.0).clamp(15.0, 20.0);
            egui::Grid::new("security-patch-dates")
                .num_columns(3)
                .min_col_width(0.0)
                .min_row_height(row_height)
                .spacing(egui::vec2(12.0, 0.0))
                .show(ui, |ui| {
                    for col in ["分区", "修改前", "修改后"] {
                        ui.label(RichText::new(col).size(11.0).color(p.secondary));
                    }
                    ui.end_row();
                    for (name, row) in PARTITIONS.iter().zip(&cells) {
                        ui.label(RichText::new(*name).monospace().size(11.0).color(p.secondary));
                        for &(value, highlight_custom) in row {
                            let color = match value {
                                Some(_) if highlight_custom && self.security_patch.reported.is_none() => p.accent,
                                Some(_) => p.text,
                                None => p.muted,
                            };
                            ui.label(
                                RichText::new(value.unwrap_or(EMPTY))
                                    .monospace()
                                    .size(11.0)
                                    .color(color),
                            );
                        }
                        ui.end_row();
                    }
                });
        });
        if open_picker {
            self.open_security_patch_picker();
        }
    }

    pub(super) fn security_patch_modal(&mut self, ctx: &egui::Context) {
        if !self.security_patch.picker_open {
            return;
        }
        if self.busy() {
            self.security_patch.picker_open = false;
            return;
        }
        self.security_patch.refresh_preview(&self.config.base, &self.config.donor);
        let p = visuals::context_palette(ctx);
        let dark = self.active_dark;
        let viewport = ctx.viewport_rect();
        let width = (viewport.width() - 56.0).clamp(276.0, 384.0);
        let max_h = (viewport.height() - 40.0).max(240.0);
        let mut close = false;
        let modal_id = egui::Id::unique("security-patch-calendar-sheet");
        let modal = egui::Modal::new(modal_id)
            .area(egui::Modal::default_area(modal_id).default_size(Vec2::new(width + 36.0, max_h.min(545.0))))
            .frame(visuals::opaque_pane(ctx, Margin::symmetric(18, 14)))
            .backdrop_color(Color32::from_black_alpha(if dark { 142 } else { 88 }))
            .show(ctx, |ui| {
                ui.set_width(width);
                ui.spacing_mut().item_spacing = Vec2::new(8.0, 5.0);
                visuals::fixed_row(ui, 28.0, |ui| {
                    ui.label(RichText::new("安全补丁日期设置").size(16.5).strong().color(p.text));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        close = accent_pill_button(ui, "完成").clicked();
                    });
                });
                subtle_divider(ui);
                egui::ScrollArea::vertical()
                    .id_salt("security-patch-modal-scroll")
                    .max_height((max_h - 54.0).max(170.0))
                    .auto_shrink([false, true])
                    .show(ui, |ui| {
                        ui.set_width(width);
                        let mut custom_mode = self.config.security_patch_date.is_some();
                        if segmented_pills(
                            ui,
                            "sp-mode-segment",
                            &[(false, "默认（取最大）"), (true, "自定义指定日期")],
                            &mut custom_mode,
                        ) {
                            if custom_mode {
                                let (y, m, d) = engine::parse_security_patch_date(&self.security_patch.input_text)
                                    .unwrap_or((self.security_patch.view_year, self.security_patch.view_month, 1));
                                self.set_custom_security_patch_date(y, m, d);
                            } else {
                                self.config.security_patch_date = None;
                                self.security_patch.reported = None;
                            }
                        }
                        ui.label(
                            RichText::new(if custom_mode {
                                "自定义模式：将 system / product / vendor 三个分区的安全补丁属性统一设为所选日期。"
                            } else {
                                "默认模式：自动取 system / product / vendor 三个分区中的最大日期（点击下方日历任意日期可直接切到自定义）。"
                            })
                            .size(11.0)
                            .color(p.secondary),
                        );
                        ui.add_space(2.0);

                        // Quick presets bar
                        let (today_y, today_m, today_d) = current_local_ymd();
                        let vy = self.security_patch.view_year;
                        let vm = self.security_patch.view_month;
                        ui.horizontal_wrapped(|ui| {
                            ui.spacing_mut().item_spacing.x = 6.0;
                            if small_button(ui, "当月 1 号")
                                .on_hover_text(format!("设为 {vy:04}-{vm:02}-01（Android 常规月度补丁日）"))
                                .clicked()
                            {
                                self.set_custom_security_patch_date(vy, vm, 1);
                            }
                            if small_button(ui, "当月 5 号")
                                .on_hover_text(format!("设为 {vy:04}-{vm:02}-05（厂商安全补丁日）"))
                                .clicked()
                            {
                                self.set_custom_security_patch_date(vy, vm, 5);
                            }
                            if small_button(ui, "本月 1 号")
                                .on_hover_text(format!("跳转到 {today_y:04}-{today_m:02}-01"))
                                .clicked()
                            {
                                self.set_custom_security_patch_date(today_y, today_m, 1);
                            }
                            if small_button(ui, "今天")
                                .on_hover_text(format!("设为 {today_y:04}-{today_m:02}-{today_d:02}"))
                                .clicked()
                            {
                                self.set_custom_security_patch_date(today_y, today_m, today_d);
                            }
                        });

                        ui.add_space(2.0);
                        // Calendar card container
                        egui::Frame::new()
                            .fill(p.pill_fill(dark, false))
                            .stroke(Stroke::new(0.75, p.border.gamma_multiply(0.65)))
                            .corner_radius(12.0)
                            .inner_margin(Margin::symmetric(10, 8))
                            .show(ui, |ui| {
                                ui.set_width((width - 22.0).max(220.0));
                                // Year & month navigation header
                                visuals::fixed_row(ui, 26.0, |ui| {
                                    if small_button(ui, "«").on_hover_text("上一年").clicked() {
                                        let (ny, nm) = shift_month(self.security_patch.view_year, self.security_patch.view_month, -12);
                                        self.security_patch.view_year = ny;
                                        self.security_patch.view_month = nm;
                                    }
                                    if small_button(ui, "‹").on_hover_text("上一月").clicked() {
                                        let (ny, nm) = shift_month(self.security_patch.view_year, self.security_patch.view_month, -1);
                                        self.security_patch.view_year = ny;
                                        self.security_patch.view_month = nm;
                                    }
                                    ui.add_space(4.0);
                                    let mut yr = self.security_patch.view_year;
                                    if ui
                                        .add(egui::DragValue::new(&mut yr).range(2018..=2099).speed(0.2).suffix(" 年"))
                                        .changed()
                                    {
                                        self.security_patch.view_year = yr;
                                    }
                                    egui::ComboBox::from_id_salt("sp-cal-month")
                                        .selected_text(format!("{} 月", self.security_patch.view_month))
                                        .width(68.0)
                                        .show_ui(ui, |ui| {
                                            for m in 1..=12 {
                                                ui.selectable_value(&mut self.security_patch.view_month, m, format!("{m} 月"));
                                            }
                                        });
                                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                        if small_button(ui, "»").on_hover_text("下一年").clicked() {
                                            let (ny, nm) = shift_month(self.security_patch.view_year, self.security_patch.view_month, 12);
                                            self.security_patch.view_year = ny;
                                            self.security_patch.view_month = nm;
                                        }
                                        if small_button(ui, "›").on_hover_text("下一月").clicked() {
                                            let (ny, nm) = shift_month(self.security_patch.view_year, self.security_patch.view_month, 1);
                                            self.security_patch.view_year = ny;
                                            self.security_patch.view_month = nm;
                                        }
                                    });
                                });

                                ui.add_space(4.0);
                                let grid_w = ui.available_width();
                                let gap_x = 4.0;
                                let cell_w = ((grid_w - gap_x * 6.0) / 7.0).floor().max(26.0);
                                let cell_h = 24.0;

                                // Weekday header row
                                ui.horizontal(|ui| {
                                    ui.spacing_mut().item_spacing.x = gap_x;
                                    for wd in WEEKDAYS {
                                        let (rect, _) = ui.allocate_exact_size(Vec2::new(cell_w, 18.0), Sense::hover());
                                        ui.painter().text(
                                            rect.center(),
                                            egui::Align2::CENTER_CENTER,
                                            wd,
                                            FontId::proportional(11.0),
                                            p.muted,
                                        );
                                    }
                                });

                                let cy = self.security_patch.view_year;
                                let cm = self.security_patch.view_month;
                                let first_wd = weekday_mon0(cy, cm, 1);
                                let dim = engine::days_in_month(cy, cm);
                                let (prev_y, prev_m) = shift_month(cy, cm, -1);
                                let prev_dim = engine::days_in_month(prev_y, prev_m);
                                let (next_y, next_m) = shift_month(cy, cm, 1);
                                let selected_ymd = self
                                    .config
                                    .security_patch_date
                                    .as_deref()
                                    .and_then(engine::parse_security_patch_date);

                                let mut picked: Option<(u32, u32, u32)> = None;
                                for week in 0..6 {
                                    ui.horizontal(|ui| {
                                        ui.spacing_mut().item_spacing.x = gap_x;
                                        for dow in 0..7 {
                                            let idx = week * 7 + dow;
                                            let (cell_y, cell_m, cell_d, in_month) = if idx < first_wd {
                                                (prev_y, prev_m, prev_dim - (first_wd - 1 - idx), false)
                                            } else if idx - first_wd < dim {
                                                (cy, cm, idx - first_wd + 1, true)
                                            } else {
                                                (next_y, next_m, idx - first_wd - dim + 1, false)
                                            };
                                            let is_selected = selected_ymd == Some((cell_y, cell_m, cell_d));
                                            let is_today = (today_y, today_m, today_d) == (cell_y, cell_m, cell_d);
                                            let is_patch_day = in_month && (cell_d == 1 || cell_d == 5);
                                            let (rect, resp) = ui.allocate_exact_size(Vec2::new(cell_w, cell_h), Sense::click());
                                            let hovered = resp.hovered();
                                            if is_selected {
                                                ui.painter().rect(
                                                    rect,
                                                    7.0,
                                                    p.accent,
                                                    Stroke::new(1.0, p.accent),
                                                    egui::StrokeKind::Inside,
                                                );
                                            } else if hovered {
                                                ui.painter().rect(
                                                    rect,
                                                    7.0,
                                                    visuals::mix_color(p.card, p.accent, 0.16),
                                                    Stroke::new(0.8, p.tonal_stroke(p.accent, dark)),
                                                    egui::StrokeKind::Inside,
                                                );
                                            } else if is_today {
                                                ui.painter().rect(
                                                    rect,
                                                    7.0,
                                                    Color32::TRANSPARENT,
                                                    Stroke::new(0.9, p.accent.gamma_multiply(0.75)),
                                                    egui::StrokeKind::Inside,
                                                );
                                            } else if is_patch_day {
                                                ui.painter().rect_filled(
                                                    rect,
                                                    7.0,
                                                    p.tonal_fill(p.accent, dark, false).gamma_multiply(0.45),
                                                );
                                            }
                                            let fg = if is_selected {
                                                let lum = 0.299 * f32::from(p.accent.r())
                                                    + 0.587 * f32::from(p.accent.g())
                                                    + 0.114 * f32::from(p.accent.b());
                                                if lum > 150.0 {
                                                    Color32::from_rgb(10, 24, 22)
                                                } else {
                                                    Color32::WHITE
                                                }
                                            } else if !in_month {
                                                p.muted.gamma_multiply(0.65)
                                            } else if is_patch_day {
                                                p.accent
                                            } else {
                                                p.text
                                            };
                                            let font = if is_selected || is_patch_day {
                                                FontId::proportional(11.8)
                                            } else {
                                                FontId::proportional(11.2)
                                            };
                                            ui.painter().text(
                                                rect.center(),
                                                egui::Align2::CENTER_CENTER,
                                                cell_d.to_string(),
                                                font,
                                                fg,
                                            );
                                            if resp
                                                .on_hover_cursor(egui::CursorIcon::PointingHand)
                                                .on_hover_text(format!("{cell_y:04}-{cell_m:02}-{cell_d:02}"))
                                                .clicked()
                                            {
                                                picked = Some((cell_y, cell_m, cell_d));
                                            }
                                        }
                                    });
                                }
                                if let Some((py, pm, pd)) = picked {
                                    self.set_custom_security_patch_date(py, pm, pd);
                                }
                            });

                        ui.add_space(4.0);
                        // Direct YYYY-MM-DD text input row
                        let valid_typed = engine::parse_security_patch_date(self.security_patch.input_text.trim());
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("日期输入").size(12.0).color(p.secondary));
                            let edit = ui.add(
                                egui::TextEdit::singleline(&mut self.security_patch.input_text)
                                    .font(FontId::monospace(12.0))
                                    .desired_width(108.0)
                                    .hint_text("2026-12-01"),
                            );
                            if edit.changed() {
                                if let Some((ty, tm, td)) = engine::parse_security_patch_date(self.security_patch.input_text.trim()) {
                                    self.set_custom_security_patch_date(ty, tm, td);
                                }
                            }
                            if let Some((ty, tm, td)) = valid_typed {
                                if self.config.security_patch_date.is_none() && small_button(ui, "应用此日期").clicked() {
                                    self.set_custom_security_patch_date(ty, tm, td);
                                }
                            } else {
                                ui.label(RichText::new("需 YYYY-MM-DD 有效日期").size(10.8).color(p.error));
                            }
                        });

                        // Compact 3-partition preview inside modal
                        ui.add_space(2.0);
                        subtle_divider(ui);
                        ui.add_space(2.0);
                        let modal_cells = self.security_patch.resolved_cells(self.config.security_patch_date.as_deref());
                        ui.horizontal_wrapped(|ui| {
                            ui.label(RichText::new("三分区预览：").size(11.0).color(p.secondary));
                            for (part, row) in PARTITIONS.iter().zip(&modal_cells) {
                                let b = row[0].0.unwrap_or(EMPTY);
                                let a = row[1].0.unwrap_or(EMPTY);
                                ui.label(
                                    RichText::new(format!("{part} {b}→{a}"))
                                        .monospace()
                                        .size(10.6)
                                        .color(if row[1].1 { p.accent } else { p.text }),
                                );
                            }
                        });
                    });
            });
        if close || modal.should_close() {
            self.security_patch.picker_open = false;
        }
    }
}
