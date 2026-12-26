//! Material, backdrop, and native-window presentation for the desktop controller.
//!
//! Images and decoded video frames share one crop mapping and Gaussian pyramid.
//! Pointer movement updates a neutral point light and panorama translation.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use eframe::egui::{self, Color32, FontId, Margin, Rect, Response, RichText, Sense, Ui, Vec2};
use egui_glass::{GlassContext, GlassStyle};

use super::{ACCENT, ACCENT_FILL, BACKGROUND, BORDER, CARD, ERROR, SECONDARY, TEXT};

#[derive(Clone, Copy)]
pub struct Palette {
    pub background: Color32, pub card: Color32, pub field: Color32, pub border: Color32,
    pub text: Color32, pub secondary: Color32, pub muted: Color32,
    pub accent: Color32, pub accent_fill: Color32, pub good: Color32, pub warning: Color32, pub error: Color32,
    pub weak: Color32, pub hover: Color32, pub active: Color32,
    pub glass_tint: Color32,
}

impl Palette {
    pub fn for_dark(dark: bool) -> Self {
        if dark {
            Self {
                background: Color32::from_rgb(15, 22, 34), card: Color32::from_rgb(26, 35, 49),
                field: Color32::from_rgb(20, 28, 40), border: Color32::from_rgb(62, 78, 100),
                text: Color32::from_rgb(238, 243, 252), secondary: Color32::from_rgb(188, 200, 218),
                muted: Color32::from_rgb(146, 162, 185), accent: Color32::from_rgb(142, 192, 255),
                accent_fill: Color32::from_rgb(36, 102, 216), good: Color32::from_rgb(112, 220, 172),
                warning: Color32::from_rgb(244, 196, 114), error: Color32::from_rgb(255, 146, 164),
                weak: Color32::from_rgb(36, 48, 66), hover: Color32::from_rgb(48, 64, 88), active: Color32::from_rgb(57, 77, 106),
                glass_tint: Color32::from_rgb(16, 24, 37),
            }
        } else {
            Self {
                background: BACKGROUND, card: CARD, field: super::FIELD, border: BORDER,
                text: TEXT, secondary: SECONDARY, muted: super::MUTED, accent: ACCENT,
                accent_fill: ACCENT_FILL, good: super::GOOD, warning: super::WARNING, error: ERROR,
                weak: Color32::from_rgb(233, 240, 250), hover: Color32::from_rgb(222, 234, 251), active: Color32::from_rgb(210, 226, 250),
                glass_tint: Color32::from_rgb(250, 252, 255),
            }
        }
    }

    pub fn for_preset(preset: ThemePreset, dark: bool) -> Self {
        use ThemePreset::*;
        let rgb = |r, g, b| Color32::from_rgb(r, g, b);
        match (preset, dark) {
            (Cloud, _) => Self::for_dark(dark),
            (Porcelain, false) => Self::daylight(rgb(240, 238, 233), rgb(26, 29, 36), rgb(58, 76, 102)),
            (Porcelain, true) => Self::night(rgb(18, 20, 23), rgb(32, 35, 41), rgb(200, 208, 220), rgb(70, 84, 106)),
            (Amethyst, false) => Self::daylight(rgb(236, 227, 249), rgb(40, 24, 62), rgb(108, 60, 166)),
            (Amethyst, true) => Self::night(rgb(14, 8, 26), rgb(31, 18, 50), rgb(200, 168, 255), rgb(108, 62, 176)),
            (Oled, false) => Self::daylight(rgb(236, 238, 241), rgb(18, 20, 25), rgb(52, 63, 82)),
            // True black AMOLED canvas (#000000) paired with elevated M3 Surface Container
            // (#181B23) and card-based glass_tint so cards never fuse into the black background.
            (Oled, true) => Self::night(Color32::BLACK, rgb(24, 27, 35), rgb(204, 212, 226), rgb(60, 78, 108)),
            (Aurora, false) => Self::daylight(rgb(216, 241, 237), rgb(15, 44, 44), rgb(16, 104, 98)),
            (Aurora, true) => Self::night(rgb(5, 21, 26), rgb(15, 40, 48), rgb(120, 230, 208), rgb(18, 108, 98)),
            (Rose, false) => Self::daylight(rgb(249, 230, 236), rgb(52, 22, 36), rgb(152, 48, 86)),
            (Rose, true) => Self::night(rgb(26, 10, 20), rgb(48, 24, 38), rgb(250, 172, 198), rgb(162, 60, 102)),
            (Amber, false) => Self::daylight(rgb(247, 237, 216), rgb(46, 30, 12), rgb(134, 74, 16)),
            (Amber, true) => Self::night(rgb(23, 16, 8), rgb(44, 32, 18), rgb(245, 198, 118), rgb(146, 86, 26)),
            (Ocean, false) => Self::daylight(rgb(220, 237, 248), rgb(16, 38, 56), rgb(18, 94, 134)),
            (Ocean, true) => Self::night(rgb(4, 15, 30), rgb(14, 32, 52), rgb(126, 208, 250), rgb(26, 96, 148)),
        }
    }

    fn daylight(background: Color32, text: Color32, accent: Color32) -> Self {
        let card = mix_color(background, Color32::WHITE, 0.84);
        Self {
            background, card, field: mix_color(background, Color32::WHITE, 0.95),
            border: mix_color(background, text, 0.14), text,
            secondary: mix_color(text, background, 0.13), muted: mix_color(text, background, 0.24),
            accent, accent_fill: accent, good: super::GOOD, warning: super::WARNING, error: ERROR,
            weak: mix_color(background, Color32::WHITE, 0.58),
            hover: mix_color(card, accent, 0.09), active: mix_color(card, accent, 0.16),
            glass_tint: mix_color(background, Color32::WHITE, 0.92),
        }
    }

    fn night(background: Color32, card: Color32, accent: Color32, accent_fill: Color32) -> Self {
        let text = mix_color(Color32::WHITE, accent, 0.06);
        Self {
            background, card, field: mix_color(background, card, 0.42),
            border: mix_color(card, accent, 0.22), text,
            secondary: mix_color(text, background, 0.18), muted: mix_color(text, background, 0.30),
            accent, accent_fill, good: Color32::from_rgb(112, 220, 172),
            warning: Color32::from_rgb(244, 196, 114), error: Color32::from_rgb(255, 146, 164),
            weak: mix_color(card, accent, 0.08), hover: mix_color(card, accent, 0.14), active: mix_color(card, accent, 0.22),
            glass_tint: card,
        }
    }

    /// Material 3 soft semantic tonal container paired with high-contrast semantic ink.
    pub fn tonal_fill(self, tone: Color32, dark: bool, glass: bool) -> Color32 {
        let solid = mix_color(self.card, tone, if dark { 0.16 } else { 0.11 });
        if glass {
            Color32::from_rgba_unmultiplied(solid.r(), solid.g(), solid.b(), if dark { 148 } else { 176 })
        } else {
            solid
        }
    }

    pub fn tonal_stroke(self, tone: Color32, dark: bool) -> Color32 {
        let mixed = mix_color(self.border, tone, if dark { 0.44 } else { 0.36 });
        Color32::from_rgba_unmultiplied(mixed.r(), mixed.g(), mixed.b(), if dark { 155 } else { 145 })
    }

    /// Translucent container fill for pills and chips resting on a glass plate.
    pub fn pill_fill(self, dark: bool, glass: bool) -> Color32 {
        if glass {
            Color32::from_rgba_unmultiplied(self.weak.r(), self.weak.g(), self.weak.b(), if dark { 122 } else { 156 })
        } else {
            self.weak
        }
    }
}

pub(super) fn mix_color(a: Color32, b: Color32, amount: f32) -> Color32 {
    let mix = |a: u8, b: u8| (a as f32 + (b as f32 - a as f32) * amount).round() as u8;
    Color32::from_rgb(mix(a.r(), b.r()), mix(a.g(), b.g()), mix(a.b(), b.b()))
}

fn preset_id() -> egui::Id { egui::Id::unique("op13::theme-preset") }

pub fn selected_preset(ctx: &egui::Context) -> ThemePreset {
    ctx.data(|data| data.get_temp(preset_id())).unwrap_or_default()
}

pub fn set_preset(ctx: &egui::Context, preset: ThemePreset) {
    ctx.data_mut(|data| data.insert_temp(preset_id(), preset));
}

pub fn palette(ui: &Ui) -> Palette { Palette::for_preset(selected_preset(ui.ctx()), ui.visuals().dark_mode) }

pub fn context_palette(ctx: &egui::Context) -> Palette {
    Palette::for_preset(selected_preset(ctx), ctx.theme() == egui::Theme::Dark)
}

pub fn adapt_color(ui: &Ui, color: Color32) -> Color32 {
    let p = palette(ui);
    match color {
        TEXT => p.text, SECONDARY => p.secondary, super::MUTED => p.muted, ACCENT => p.accent,
        super::GOOD => p.good, super::WARNING => p.warning, ERROR => p.error, _ => color,
    }
}

fn material_id() -> egui::Id {
    egui::Id::unique("op13::glass-enabled")
}

pub fn glass_enabled(ui: &Ui) -> bool {
    ui.ctx().data(|data| data.get_temp(material_id())).unwrap_or(false)
}

#[derive(Clone, Copy, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ThemeMode { #[default] Light, Dark, System }

impl ThemeMode {
    pub fn preference(self) -> egui::ThemePreference {
        match self { Self::Light => egui::ThemePreference::Light, Self::Dark => egui::ThemePreference::Dark, Self::System => egui::ThemePreference::System }
    }
}

/// A color family is independent of the light/dark/system preference.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ThemePreset { #[default] Cloud, Porcelain, Amethyst, Oled, Aurora, Rose, Amber, Ocean }

impl ThemePreset {
    pub const ALL: [Self; 8] = [Self::Cloud, Self::Porcelain, Self::Amethyst, Self::Oled, Self::Aurora, Self::Rose, Self::Amber, Self::Ocean];

    pub fn key(self) -> &'static str {
        match self { Self::Cloud => "cloud", Self::Porcelain => "porcelain", Self::Amethyst => "amethyst", Self::Oled => "oled", Self::Aurora => "aurora", Self::Rose => "rose", Self::Amber => "amber", Self::Ocean => "ocean" }
    }

    pub fn from_key(key: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|preset| preset.key().eq_ignore_ascii_case(key))
    }

    pub fn label(self) -> &'static str {
        match self { Self::Cloud => "云境", Self::Porcelain => "月白", Self::Amethyst => "深紫", Self::Oled => "纯黑", Self::Aurora => "极光", Self::Rose => "玫瑰", Self::Amber => "琥珀", Self::Ocean => "深海" }
    }

    pub fn description(self) -> &'static str {
        match self { Self::Cloud => "冰蓝与柔光", Self::Porcelain => "温润的中性色", Self::Amethyst => "紫晶与暮色", Self::Oled => "纯黑与银灰", Self::Aurora => "薄荷与流光", Self::Rose => "玫瑰与霞光", Self::Amber => "暖金与沙丘", Self::Ocean => "深蓝与潮汐" }
    }

    pub fn preferred_dark(self) -> bool { matches!(self, Self::Amethyst | Self::Oled | Self::Aurora | Self::Ocean) }

    pub fn preferred_mode(self) -> ThemeMode {
        if self.preferred_dark() { ThemeMode::Dark } else { ThemeMode::Light }
    }

    pub fn backdrop_label(self, dark: bool) -> String {
        if self == Self::Oled && dark { "纯黑 · 黑色背景".into() } else { format!("{} · 内置全景", self.label()) }
    }
}

#[derive(Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Crop { pub zoom: f32, pub x: f32, pub y: f32 }

impl Default for Crop { fn default() -> Self { Self { zoom: 1.0, x: 0.0, y: 0.0 } } }

#[derive(Clone, Default, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct SceneSettings { pub path: Option<String>, pub crop: Crop }

#[derive(Clone, Default, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct PresetScenes { pub light: SceneSettings, pub dark: SceneSettings }

#[derive(Clone, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct AppearanceSettings {
    /// Kept for migration from the original single-background settings file.
    pub background: Option<String>,
    pub zoom: f32,
    pub glass: bool,
    pub motion: bool,
    pub theme: ThemeMode,
    pub preset: ThemePreset,
    pub preset_scenes: BTreeMap<ThemePreset, PresetScenes>,
    pub light: SceneSettings,
    pub dark: SceneSettings,
    pub parallax: f32,
    pub chrome: f32,
    pub blur: f32,
    pub refraction: f32,
    pub tint: f32,
    pub light_height: f32,
    pub light_radius: f32,
    pub light_intensity: f32,
    pub roughness: f32,
    pub video_paused: bool,
    pub video_fps: u32,
}

impl Default for AppearanceSettings {
    fn default() -> Self {
        Self { background: None, zoom: 1.0, glass: true, motion: true, theme: ThemeMode::Light,
            preset: ThemePreset::Cloud, preset_scenes: BTreeMap::new(),
            light: SceneSettings::default(), dark: SceneSettings::default(), parallax: 0.018,
            chrome: 0.72, blur: 8.0, refraction: 60.0, tint: 0.56,
            light_height: 240.0, light_radius: 110.0, light_intensity: 0.8, roughness: 0.3,
            video_paused: false, video_fps: 24 }
    }
}

impl AppearanceSettings {
    #[cfg(test)]
    fn path() -> Option<PathBuf> { None }

    #[cfg(not(test))]
    fn path() -> Option<PathBuf> {
        std::env::var_os("OP13_UI_SETTINGS_PATH").map(PathBuf::from).or_else(|| {
            std::env::var_os("LOCALAPPDATA").map(|path| PathBuf::from(path).join("OnePlus13-HyperOS4").join("ui.json"))
        })
    }

    pub fn load() -> Self {
        let mut settings = Self::path().and_then(|path| std::fs::File::open(path).ok())
            .and_then(|file| serde_json::from_reader::<_, Self>(file).ok()).unwrap_or_default();
        settings.normalize();
        settings
    }

    fn normalize(&mut self) {
        if !self.zoom.is_finite() || !(0.5..=2.0).contains(&self.zoom) { self.zoom = 1.0; }
        if self.light.path.is_none() { self.light.path = self.background.take(); }
        let mut scenes = vec![&mut self.light, &mut self.dark];
        for pair in self.preset_scenes.values_mut() { scenes.extend([&mut pair.light, &mut pair.dark]); }
        for scene in scenes {
            scene.crop.zoom = finite_clamp(scene.crop.zoom, 1.0, 3.0, 1.0);
            scene.crop.x = finite_clamp(scene.crop.x, -1.0, 1.0, 0.0);
            scene.crop.y = finite_clamp(scene.crop.y, -1.0, 1.0, 0.0);
        }
        self.parallax = finite_clamp(self.parallax, 0.0, 0.05, 0.018);
        self.chrome = finite_clamp(self.chrome, 0.3, 1.0, 0.72);
        self.blur = finite_clamp(self.blur, 0.0, 24.0, 8.0);
        self.refraction = finite_clamp(self.refraction, 0.0, 90.0, 60.0);
        self.tint = finite_clamp(self.tint, 0.2, 0.9, 0.56);
        self.light_height = finite_clamp(self.light_height, 80.0, 600.0, 240.0);
        self.light_radius = finite_clamp(self.light_radius, 1.0, 150.0, 110.0);
        self.light_intensity = finite_clamp(self.light_intensity, 0.0, 2.0, 0.8);
        self.roughness = finite_clamp(self.roughness, 0.1, 0.7, 0.3);
        self.video_fps = self.video_fps.clamp(12, 30);
    }

    pub fn scene(&self, dark: bool) -> &SceneSettings {
        if self.preset == ThemePreset::Cloud { return if dark { &self.dark } else { &self.light }; }
        static EMPTY: SceneSettings = SceneSettings { path: None, crop: Crop { zoom: 1.0, x: 0.0, y: 0.0 } };
        self.preset_scenes.get(&self.preset).map(|pair| if dark { &pair.dark } else { &pair.light }).unwrap_or(&EMPTY)
    }

    pub fn scene_mut(&mut self, dark: bool) -> &mut SceneSettings {
        if self.preset == ThemePreset::Cloud { return if dark { &mut self.dark } else { &mut self.light }; }
        let pair = self.preset_scenes.entry(self.preset).or_default();
        if dark { &mut pair.dark } else { &mut pair.light }
    }

    /// True if either light or dark scene of `preset` has a custom media path or non-default crop.
    pub fn is_preset_customized(&self, preset: ThemePreset) -> bool {
        let modified = |scene: &SceneSettings| scene.path.is_some() || scene.crop != Crop::default();
        if preset == ThemePreset::Cloud {
            modified(&self.light) || modified(&self.dark)
        } else {
            self.preset_scenes.get(&preset).is_some_and(|pair| modified(&pair.light) || modified(&pair.dark))
        }
    }

    /// Restores one family's two scenes without selecting it or changing other families.
    /// The active family also returns to its recommended mode, preserving System.
    pub fn reset_preset(&mut self, preset: ThemePreset) -> bool {
        if preset == ThemePreset::Cloud {
            self.background = None;
            self.light = SceneSettings::default();
            self.dark = SceneSettings::default();
        }
        self.preset_scenes.remove(&preset);
        let active = preset == self.preset;
        if active && self.theme != ThemeMode::System { self.theme = preset.preferred_mode(); }
        active
    }

    pub fn save(&self) -> Result<(), String> {
        let Some(path) = Self::path() else { return Ok(()) };
        let result = (|| -> Result<(), Box<dyn std::error::Error>> {
            if let Some(parent) = path.parent() { std::fs::create_dir_all(parent)?; }
            std::fs::write(path, serde_json::to_vec_pretty(self)?)?;
            Ok(())
        })();
        result.map_err(|error| format!("界面设置未能保存：{error}"))
    }
}

fn finite_clamp(value: f32, min: f32, max: f32, fallback: f32) -> f32 {
    if value.is_finite() { value.clamp(min, max) } else { fallback }
}

#[cfg(test)]
mod theme_tests {
    use super::*;

    #[test]
    fn panorama_preserves_crop_and_full_bidirectional_travel_at_edges() {
        for bounds_size in [egui::vec2(1320.0, 740.0), egui::vec2(880.0, 493.0), egui::vec2(620.0, 820.0)] {
            let bounds = Rect::from_min_size(egui::pos2(12.0, 36.0), bounds_size);
            for image in [egui::vec2(1600.0, 1000.0), egui::vec2(1000.0, 1800.0)] {
                for zoom in [1.0, 3.0] {
                    for x in [-1.0, 0.0, 1.0] {
                        for y in [-1.0, 0.0, 1.0] {
                            let crop = Crop { zoom, x, y };
                            let base = mapped_rect(bounds, image, crop, Vec2::ZERO, 0.0);
                            let base_uv = (bounds.center() - base.min) / base.size();
                            for follow in [0.018, 0.05] {
                                let neutral = mapped_rect(bounds, image, crop, Vec2::ZERO, follow * 2.0);
                                let uv = (bounds.center() - neutral.min) / neutral.size();
                                assert!((base_uv - uv).length() < 0.00001, "changing follow must preserve crop");
                                let travel = bounds_size.x.min(bounds_size.y) * follow;
                                for direction in [egui::vec2(-1.0, -1.0), egui::vec2(1.0, 1.0)] {
                                    let motion = direction * travel;
                                    let moved = mapped_rect(bounds, image, crop, motion, follow * 2.0);
                                    assert!(moved.expand(0.001).contains_rect(bounds), "panorama must cover viewport");
                                    assert!((moved.center() - neutral.center() - motion).length() < 0.001,
                                        "crop edge must not consume panorama travel");
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn pointer_light_fades_at_last_position_and_reenters_without_drift() {
        let ctx = egui::Context::default();
        let bounds = Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1320.0, 740.0));
        let position = egui::pos2(720.0, 420.0);
        let mut light = PointerLight::default();
        for _ in 0..20 {
            let output = ctx.run_ui(egui::RawInput { screen_rect: Some(bounds), ..Default::default() }, |ui| {
                ctx.data_mut(|data| data.insert_temp(sampled_pointer_id(), Some(position)));
                light = update_pointer_light(ui, true);
            });
            output.drop_without_applying_deltas();
        }
        assert_eq!(light.center, position);
        assert_eq!(light.alpha, 1.0);
        for _ in 0..45 {
            let output = ctx.run_ui(egui::RawInput { screen_rect: Some(bounds), ..Default::default() }, |ui| {
                ctx.data_mut(|data| data.insert_temp(sampled_pointer_id(), None::<egui::Pos2>));
                light = update_pointer_light(ui, true);
            });
            output.drop_without_applying_deltas();
            assert_eq!(light.center, position, "departed source must not move toward a synthetic position");
        }
        assert_eq!(light.alpha, 0.0, "departed source must fully extinguish");
        let reentry = egui::pos2(400.0, 280.0);
        let output = ctx.run_ui(egui::RawInput { screen_rect: Some(bounds), ..Default::default() }, |ui| {
            ctx.data_mut(|data| data.insert_temp(sampled_pointer_id(), Some(reentry)));
            light = update_pointer_light(ui, true);
        });
        output.drop_without_applying_deltas();
        assert_eq!(light.center, reentry);
        assert!(light.alpha > 0.0);
    }

    #[test]
    fn off_window_and_out_of_bounds_pointer_rejects_light_and_stops_idle_repaints() {
        let ctx = egui::Context::default();
        let bounds = Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1320.0, 740.0));
        let inside = egui::pos2(640.0, 360.0);
        let mut light = PointerLight::default();
        for _ in 0..25 {
            ctx.run_ui(egui::RawInput { screen_rect: Some(bounds), ..Default::default() }, |ui| {
                ctx.data_mut(|data| data.insert_temp(sampled_pointer_id(), Some(inside)));
                light = update_pointer_light(ui, true);
            }).drop_without_applying_deltas();
        }
        assert_eq!(light.center, inside);
        assert_eq!(light.alpha, 1.0);
        // Out-of-bounds coordinates (left/top/right/bottom outside window) must be treated identically to off-window.
        for outside in [
            egui::pos2(-1.0, 360.0),
            egui::pos2(1325.0, 360.0),
            egui::pos2(640.0, -4.0),
            egui::pos2(640.0, 745.0),
        ] {
            for _ in 0..45 {
                ctx.run_ui(egui::RawInput { screen_rect: Some(bounds), ..Default::default() }, |ui| {
                    ctx.data_mut(|data| data.insert_temp(sampled_pointer_id(), Some(outside)));
                    light = update_pointer_light(ui, true);
                }).drop_without_applying_deltas();
                assert_eq!(light.center, inside, "out-of-bounds cursor {outside:?} must never pull light center");
            }
            assert_eq!(light.alpha, 0.0, "out-of-bounds cursor {outside:?} must extinguish light");
        }
    }

    #[test]
    fn light_radius_migrates_and_persists_independently_of_source_height() {
        let mut settings: AppearanceSettings = serde_json::from_str(r#"{"light_height":330.0}"#).unwrap();
        settings.normalize();
        assert_eq!(settings.light_radius, 110.0);
        settings.light_radius = 76.0;
        let restored: AppearanceSettings = serde_json::from_slice(&serde_json::to_vec(&settings).unwrap()).unwrap();
        assert_eq!(restored.light_radius, 76.0);
        assert_eq!(restored.light_height, 330.0);
        // Verify continuous 1..=150 contract at boundaries and interior points.
        for valid in [1.0_f32, 2.0, 37.0, 110.0, 149.0, 150.0] {
            settings.light_radius = valid;
            settings.normalize();
            assert_eq!(settings.light_radius, valid, "1..=150 interior value {valid} must be preserved");
        }
        for (input, expected) in [(f32::NAN, 110.0), (0.0, 1.0), (-1.0, 1.0), (150.5, 150.0), (420.0, 150.0), (900.0, 150.0)] {
            settings.light_radius = input;
            settings.normalize();
            assert_eq!(settings.light_radius, expected);
        }
    }

    #[test]
    fn legacy_wallpaper_and_theme_survive_preset_migration() {
        let mut settings: AppearanceSettings = serde_json::from_str(r#"{
            "background": "E:/壁纸/旧图.png", "theme": "system",
            "dark": { "path": "E:/壁纸/夜景.mp4", "crop": { "zoom": 1.8, "x": 0.2, "y": -0.3 } }
        }"#).unwrap();
        settings.normalize();
        assert!(settings.theme == ThemeMode::System);
        assert_eq!(settings.preset, ThemePreset::Cloud);
        assert_eq!(settings.scene(false).path.as_deref(), Some("E:/壁纸/旧图.png"));
        assert_eq!(settings.scene(true).path.as_deref(), Some("E:/壁纸/夜景.mp4"));
        assert_eq!(settings.scene(true).crop.zoom, 1.8);
        settings.preset = ThemePreset::Amethyst;
        assert!(settings.scene(false).path.is_none());
        assert!(settings.scene(true).path.is_none());
        settings.preset = ThemePreset::Cloud;
        assert_eq!(settings.scene(false).path.as_deref(), Some("E:/壁纸/旧图.png"));
    }

    #[test]
    fn every_family_retains_both_media_scenes_after_json_restart() {
        let mut settings = AppearanceSettings::default();
        for (index, preset) in ThemePreset::ALL.into_iter().enumerate() {
            settings.preset = preset;
            assert!(!settings.is_preset_customized(preset));
            for dark in [false, true] {
                let scene = settings.scene_mut(dark);
                scene.path = Some(format!("E:/壁纸/{}/{}/背景.{}", preset.key(), dark, if dark { "mp4" } else { "png" }));
                scene.crop = Crop { zoom: 1.1 + index as f32 * 0.1, x: if dark { 0.25 } else { -0.4 }, y: 0.15 };
            }
            assert!(settings.is_preset_customized(preset));
        }
        settings.theme = ThemeMode::System;
        let mut restored: AppearanceSettings = serde_json::from_slice(&serde_json::to_vec(&settings).unwrap()).unwrap();
        restored.normalize();
        for (index, preset) in ThemePreset::ALL.into_iter().enumerate() {
            restored.preset = preset;
            for dark in [false, true] {
                let scene = restored.scene(dark);
                assert_eq!(scene.path.as_deref(), Some(format!("E:/壁纸/{}/{}/背景.{}", preset.key(), dark, if dark { "mp4" } else { "png" }).as_str()));
                assert_eq!(scene.crop.zoom, 1.1 + index as f32 * 0.1);
                assert_eq!(scene.crop.x, if dark { 0.25 } else { -0.4 });
            }
        }
        restored.preset = ThemePreset::Oled;
        *restored.scene_mut(true) = SceneSettings::default();
        assert!(restored.scene(true).path.is_none());
        assert!(restored.scene(false).path.is_some());
        assert!(restored.is_preset_customized(ThemePreset::Oled));
        restored.preset = ThemePreset::Amethyst;
        assert!(restored.scene(true).path.is_some());
        assert!(restored.theme == ThemeMode::System);
    }

    #[test]
    fn reset_each_family_survives_restart_and_keeps_other_families() {
        let mut original = AppearanceSettings::default();
        for preset in ThemePreset::ALL {
            original.preset = preset;
            for dark in [false, true] {
                let scene = original.scene_mut(dark);
                scene.path = Some(format!("E:/壁纸/{}/{}.{}", preset.key(), dark, if dark { "mp4" } else { "jpg" }));
                scene.crop = Crop { zoom: 1.8, x: if dark { 0.2 } else { -0.4 }, y: 0.3 };
            }
        }
        original.chrome = 0.86;
        original.blur = 17.0;
        original.light_radius = 135.0;
        original.zoom = 1.25;
        for target in ThemePreset::ALL {
            let mut settings = original.clone();
            let active = if target == ThemePreset::Cloud { ThemePreset::Ocean } else { ThemePreset::Cloud };
            settings.preset = active;
            settings.theme = ThemeMode::Dark;
            assert!(!settings.reset_preset(target));
            assert!(!settings.is_preset_customized(target));
            assert_eq!(settings.preset, active);
            assert!(settings.theme == ThemeMode::Dark);
            let mut restored: AppearanceSettings = serde_json::from_slice(&serde_json::to_vec(&settings).unwrap()).unwrap();
            restored.normalize();
            assert_eq!(restored.preset, active);
            assert!(restored.theme == ThemeMode::Dark);
            assert_eq!(restored.chrome, 0.86);
            assert_eq!(restored.blur, 17.0);
            assert_eq!(restored.light_radius, 135.0);
            assert_eq!(restored.zoom, 1.25);
            for preset in ThemePreset::ALL {
                restored.preset = preset;
                for dark in [false, true] {
                    let scene = restored.scene(dark);
                    if preset == target {
                        assert!(scene.path.is_none(), "{target:?}/{dark}: reset wallpaper survived restart");
                        assert!(scene.crop == Crop::default(), "{target:?}/{dark}: crop was not reset");
                    } else {
                        assert_eq!(scene.path.as_deref(), Some(format!("E:/壁纸/{}/{}.{}", preset.key(), dark, if dark { "mp4" } else { "jpg" }).as_str()));
                        assert!(scene.crop == Crop { zoom: 1.8, x: if dark { 0.2 } else { -0.4 }, y: 0.3 });
                    }
                }
            }
        }
    }

    #[test]
    fn active_family_reset_uses_recommended_mode_and_preserves_system() {
        for preset in ThemePreset::ALL {
            for mode in [ThemeMode::Light, ThemeMode::Dark, ThemeMode::System] {
                let mut settings = AppearanceSettings::default();
                settings.preset = preset;
                settings.theme = mode;
                settings.scene_mut(false).path = Some("E:/白天.jpg".into());
                settings.scene_mut(true).path = Some("E:/夜晚.mp4".into());
                settings.scene_mut(false).crop = Crop { zoom: 2.0, x: 0.4, y: -0.3 };
                settings.scene_mut(true).crop = Crop { zoom: 1.4, x: -0.2, y: 0.6 };
                assert!(settings.reset_preset(preset));
                assert_eq!(settings.preset, preset);
                assert!(settings.theme == if mode == ThemeMode::System { ThemeMode::System } else { preset.preferred_mode() });
                for dark in [false, true] {
                    assert!(settings.scene(dark).path.is_none());
                    assert!(settings.scene(dark).crop == Crop::default());
                }
            }
        }
    }

    #[test]
    fn cloud_reset_does_not_restore_legacy_wallpaper_on_restart() {
        let mut settings: AppearanceSettings = serde_json::from_str(r#"{
            "background": "E:/壁纸/迁移前.jpg", "theme": "system",
            "light": { "path": "E:/壁纸/替换后.jpg", "crop": { "zoom": 1.6, "x": 0.2, "y": -0.3 } },
            "dark": { "path": "E:/壁纸/夜间.mp4" }
        }"#).unwrap();
        settings.normalize();
        assert!(settings.background.is_some());
        assert!(settings.reset_preset(ThemePreset::Cloud));
        let mut restored: AppearanceSettings = serde_json::from_slice(&serde_json::to_vec(&settings).unwrap()).unwrap();
        restored.normalize();
        assert!(restored.background.is_none());
        assert!(restored.theme == ThemeMode::System);
        for dark in [false, true] {
            assert!(restored.scene(dark).path.is_none());
            assert!(restored.scene(dark).crop == Crop::default());
        }
    }

    #[test]
    fn preset_crop_validation_covers_all_slots() {
        let mut settings = AppearanceSettings::default();
        settings.preset = ThemePreset::Aurora;
        settings.scene_mut(true).crop = Crop { zoom: f32::NAN, x: f32::INFINITY, y: -5.0 };
        settings.scene_mut(false).crop = Crop { zoom: 9.0, x: -4.0, y: f32::NEG_INFINITY };
        settings.normalize();
        assert_eq!(settings.scene(true).crop.zoom, 1.0);
        assert_eq!(settings.scene(true).crop.x, 0.0);
        assert_eq!(settings.scene(true).crop.y, -1.0);
        assert_eq!(settings.scene(false).crop.zoom, 3.0);
        assert_eq!(settings.scene(false).crop.x, -1.0);
        assert_eq!(settings.scene(false).crop.y, 0.0);
    }

    fn contrast(a: Color32, b: Color32) -> f32 {
        let luminance = |color: Color32| {
            let channel = |value: u8| { let value = value as f32 / 255.0; if value <= 0.04045 { value / 12.92 } else { ((value + 0.055) / 1.055).powf(2.4) } };
            channel(color.r()) * 0.2126 + channel(color.g()) * 0.7152 + channel(color.b()) * 0.0722
        };
        let (a, b) = (luminance(a), luminance(b));
        (a.max(b) + 0.05) / (a.min(b) + 0.05)
    }

    #[test]
    fn all_solid_presets_keep_small_text_and_primary_buttons_readable() {
        for preset in ThemePreset::ALL {
            // Test both recommended mode and freely swapped light/dark mode.
            for dark in [preset.preferred_dark(), !preset.preferred_dark()] {
                let p = Palette::for_preset(preset, dark);
                for (role, color) in [
                    ("text", p.text),
                    ("secondary", p.secondary),
                    ("muted", p.muted),
                    ("accent", p.accent),
                    ("good", p.good),
                    ("warning", p.warning),
                    ("error", p.error),
                ] {
                    for (surface_name, surface) in [("card", p.card), ("field", p.field), ("weak", p.weak)] {
                        let ratio = contrast(color, surface);
                        assert!(ratio >= 4.5, "{preset:?}/dark={dark}: {role} {color:?} on {surface_name} {surface:?} has contrast {ratio:.2} < 4.5");
                    }
                }
                // Background readability (title bar, workspace chrome, compact tabs).
                assert!(contrast(p.text, p.background) >= 7.0, "{preset:?}/dark={dark}: text on background");
                assert!(contrast(p.secondary, p.background) >= 4.5, "{preset:?}/dark={dark}: secondary on background");
                assert!(contrast(p.muted, p.background) >= 4.5, "{preset:?}/dark={dark}: muted on background");
                // Distinct typographic contrast ladder (text > secondary > muted).
                assert!(contrast(p.text, p.card) > contrast(p.secondary, p.card), "{preset:?}/dark={dark}: text vs secondary hierarchy");
                assert!(contrast(p.secondary, p.card) > contrast(p.muted, p.card), "{preset:?}/dark={dark}: secondary vs muted hierarchy");
                // Primary CTA button and semantic tonal badges.
                assert!(contrast(Color32::WHITE, p.accent_fill) >= 4.5, "{preset:?}/dark={dark}: primary button");
                for (name, tone) in [("accent", p.accent), ("good", p.good), ("warning", p.warning), ("error", p.error)] {
                    let container = p.tonal_fill(tone, dark, false);
                    let ratio = contrast(tone, container);
                    assert!(ratio >= 4.5, "{preset:?}/dark={dark}: semantic badge {name} contrast {ratio:.2} < 4.5");
                }
            }
        }
    }

    #[test]
    fn dark_oled_builtin_is_black() {
        let p = Palette::for_preset(ThemePreset::Oled, true);
        assert_eq!(p.background, Color32::BLACK);
        // Surface container and glass tint must stay elevated above pure black so cards do not fuse.
        assert!(p.card.r() >= 20 && p.card.b() >= 28);
        assert_ne!(p.glass_tint, Color32::BLACK);
        let image = backdrop_scene(ThemePreset::Oled, true);
        assert!(image.pixels.iter().all(|pixel| *pixel == Color32::BLACK));
    }

    #[test]
    fn animated_logo_gif_clarity_and_exact_variant_contract() {
        let ctx = egui::Context::default();
        let logo = AnimatedLogo::load(&ctx).expect("embedded multi-scale GIF sprite atlas must load");
        assert!(logo.manifest.frames > 1);
        for (logical, scale) in [(64.0_f32, 1.0_f32), (80.0, 1.0), (64.0, 1.25), (80.0, 1.25), (64.0, 1.5), (80.0, 1.5), (80.0, 2.0)] {
            let physical = (logical * scale).round() as u32;
            let variant = logo.variant_for(physical);
            assert_eq!(variant.size_px, physical, "exact pre-restored variant must match {logical}pt @ {scale}x");
        }
        let (first_frame, next_delay) = logo.frame_at(0);
        assert_eq!(first_frame, 0);
        assert!(next_delay.is_some());
    }
}

pub struct Materials {
    glass: Option<GlassContext>,
    flat_backdrop: egui::TextureHandle,
    default_backdrops: BTreeMap<(ThemePreset, bool), egui::ColorImage>,
    warmed_backdrop: Option<((ThemePreset, bool), std::sync::mpsc::Receiver<egui::ColorImage>)>,
    image_size: Vec2,
    previous: Option<BackdropFade>,
    current_crop: Crop,
    logo: Option<AnimatedLogo>,
    pointer_sampler: Option<Box<dyn Fn() -> Option<egui::Pos2>>>,
    pub frames_uploaded: u64,
    pub revision: u32,
    pub renderer: String,
}

struct BackdropFade {
    texture: egui::TextureHandle,
    size: Vec2,
    crop: Crop,
    last_frame: Option<Instant>,
    elapsed: Duration,
}

impl Materials {
    pub fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let preset = selected_preset(&cc.egui_ctx);
        let dark = cc.egui_ctx.theme() == egui::Theme::Dark;
        let mut defaults = BTreeMap::new();
        defaults.insert((preset, dark), backdrop_scene(preset, dark));
        let scene = &defaults[&(preset, dark)];
        let mut renderer = "OpenGL · 实色界面".to_owned();
        let glass = cc.wgpu_render_state.as_ref().and_then(|render_state| {
            let adapter = render_state.adapter.get_info();
            renderer = format!("WGPU · {:?} · {}", adapter.backend, adapter.name);
            match GlassContext::new(&cc.egui_ctx, render_state, 1) {
                Ok(glass) => {
                    glass.set_fonts(super::font_definitions());
                    if let Err(error) = glass.set_backdrop(scene) {
                        eprintln!("Glass backdrop unavailable: {error}");
                        return None;
                    }
                    Some(glass)
                }
                Err(error) => {
                    eprintln!("Glass material unavailable: {error}");
                    None
                }
            }
        });
        let flat_backdrop = cc.egui_ctx.load_texture("op13::wallpaper", scene.clone(), egui::TextureOptions::LINEAR);
        let image_size = Vec2::new(scene.size[0] as f32, scene.size[1] as f32);
        let logo = match AnimatedLogo::load(&cc.egui_ctx) {
            Ok(logo) => Some(logo),
            Err(error) => { eprintln!("Logo asset unavailable: {error}"); None }
        };
        // egui retains its previous logical hover position until the next input
        // event after zoom. Query this window's client cursor in physical pixels
        // so a stationary pointer also stays registered during scale changes.
        #[cfg(windows)]
        let pointer_sampler = cc.winit_window().cloned().map(|window| {
            Box::new(move || {
                let cursor = desktop_cursor_position()?;
                let origin = window.inner_position().ok()?;
                Some(egui::pos2((cursor[0] - origin.x) as f32, (cursor[1] - origin.y) as f32))
            }) as Box<dyn Fn() -> Option<egui::Pos2>>
        });
        #[cfg(not(windows))]
        let pointer_sampler = None;
        let mut materials = Self { glass, flat_backdrop, default_backdrops: defaults, warmed_backdrop: None, image_size, previous: None, current_crop: Crop::default(), logo, pointer_sampler, frames_uploaded: 0, revision: 0, renderer };
        if cc.winit_window().is_some() { materials.warm_other_mode(preset, dark); }
        materials
    }

    pub fn supports_glass(&self) -> bool {
        self.glass.is_some()
    }

    pub fn set_background(&mut self, ctx: &egui::Context, image: &egui::ColorImage, animate: bool) -> Result<(), String> {
        if let Some(glass) = &self.glass {
            glass.update_backdrop(image).map_err(|error| format!("玻璃背景更新失败：{error}"))?;
        }
        if animate {
            self.previous = Some(BackdropFade {
                texture: self.flat_backdrop.clone(), size: self.image_size, crop: self.current_crop,
                last_frame: None, elapsed: Duration::ZERO,
            });
            self.flat_backdrop = ctx.load_texture("op13::wallpaper-transition", image.clone(), egui::TextureOptions::LINEAR);
        } else {
            self.previous = None;
            self.flat_backdrop.set(image.clone(), egui::TextureOptions::LINEAR);
        }
        self.image_size = Vec2::new(image.size[0] as f32, image.size[1] as f32);
        self.revision += 1;
        Ok(())
    }

    pub fn update_frame(&mut self, image: &egui::ColorImage) -> Result<(), String> {
        if let Some(glass) = &self.glass { glass.update_backdrop(image).map_err(|error| format!("视频背景更新失败：{error}"))?; }
        self.flat_backdrop.set(image.clone(), egui::TextureOptions::LINEAR);
        self.image_size = Vec2::new(image.size[0] as f32, image.size[1] as f32);
        self.frames_uploaded += 1;
        Ok(())
    }

    pub fn restore_default(&mut self, ctx: &egui::Context, preset: ThemePreset, dark: bool, animate: bool) -> Result<(), String> {
        if let Some((key, rx)) = &self.warmed_backdrop {
            match rx.try_recv() {
                Ok(scene) => {
                    self.default_backdrops.insert(*key, scene);
                    self.warmed_backdrop = None;
                }
                Err(std::sync::mpsc::TryRecvError::Disconnected) => self.warmed_backdrop = None,
                Err(std::sync::mpsc::TryRecvError::Empty) => {}
            }
        }
        let scene = self.default_backdrops.remove(&(preset, dark)).unwrap_or_else(|| backdrop_scene(preset, dark));
        let result = self.set_background(ctx, &scene, animate);
        self.default_backdrops.insert((preset, dark), scene);
        if ctx.input(|input| input.viewport().native_pixels_per_point.is_some()) {
            self.warm_other_mode(preset, dark);
        }
        result
    }

    fn warm_other_mode(&mut self, preset: ThemePreset, dark: bool) {
        let key = (preset, !dark);
        if self.default_backdrops.contains_key(&key) || self.warmed_backdrop.is_some() { return; }
        let (tx, rx) = std::sync::mpsc::sync_channel(1);
        if std::thread::Builder::new().name("hyperos-wallpaper-warmup".into()).spawn(move || {
            let _ = tx.send(backdrop_scene(key.0, key.1));
        }).is_ok() {
            self.warmed_backdrop = Some((key, rx));
        }
    }

    pub fn prepare(&mut self, ui: &mut Ui, settings: &AppearanceSettings) {
        let enabled = settings.glass && self.supports_glass();
        ui.ctx().data_mut(|data| data.insert_temp(material_id(), enabled));
        ui.style_mut().animation_time = if settings.motion { 0.18 } else { 0.0 };
        let rect = ui.max_rect();
        let p = palette(ui);
        let raw_pointer = ui.ctx().pointer_hover_pos();
        let pointer = raw_pointer.and_then(|raw| {
            self.pointer_sampler.as_ref().and_then(|sample| sample())
                .map(|physical| (physical.to_vec2() / ui.ctx().pixels_per_point()).to_pos2()).or(Some(raw))
        }).filter(|point| rect.contains(*point));
        ui.ctx().data_mut(|data| data.insert_temp(egui::Id::unique("op13::capture-enabled"), std::env::var_os("OP13_UI_CAPTURE_DIR").is_some()));
        ui.ctx().data_mut(|data| data.insert_temp(sampled_pointer_id(), pointer));
        let light = update_pointer_light(ui, settings.motion);
        let panorama = if settings.motion { light.offset * (rect.height().min(rect.width()) * settings.parallax) } else { Vec2::ZERO };
        let sc = settings.scene(ui.visuals().dark_mode);
        let crop = sc.crop;
        let has_custom_media = sc.path.is_some();
        self.current_crop = crop;
        let overscan = if settings.motion && settings.parallax > 0.0 { settings.parallax * 2.0 } else { 0.0 };
        let image = mapped_rect(rect, self.image_size, crop, panorama, overscan);
        ui.painter().rect_filled(rect, 0.0, p.background);
        let uv = Rect::from_min_max(egui::Pos2::ZERO, egui::pos2(1.0, 1.0));
        if enabled { egui_glass::show_backdrop_mapped(ui, image, rect, p.background); }
        else { ui.painter().image(self.flat_backdrop.id(), image, uv, Color32::WHITE); }
        if let Some(previous) = &mut self.previous {
            let now = Instant::now();
            if let Some(last) = previous.last_frame.replace(now) {
                // A delayed paint should not consume the entire transition.
                previous.elapsed += now.duration_since(last).min(Duration::from_millis(32));
            }
            let t = (previous.elapsed.as_secs_f32() / 0.26).min(1.0);
            if settings.motion && t < 1.0 {
                let fade = 1.0 - t * t * (3.0 - 2.0 * t);
                ui.painter().image(previous.texture.id(), mapped_rect(rect, previous.size, previous.crop, panorama, overscan), uv, Color32::from_white_alpha((fade * 255.0) as u8));
                ui.ctx().request_repaint();
            } else { self.previous = None; }
        }
        paint_scene_chrome(ui, rect, p.background, settings.chrome, has_custom_media && !enabled);
        ui.ctx().data_mut(|data| data.insert_temp(egui::Id::unique("op13::backdrop-mapping"), image));
        let frame = FrameMaterial { blur: settings.blur, refraction: settings.refraction, tint: settings.tint,
            light: light.center, height: settings.light_height, radius: settings.light_radius, intensity: settings.light_intensity * light.alpha,
            roughness: settings.roughness, viewer: rect.center(), motion: settings.motion };
        ui.ctx().data_mut(|data| { data.insert_temp(frame_material_id(), frame); if let Some(logo) = &self.logo { data.insert_temp(logo_id(), logo.clone()); } });
    }

    pub fn preview(&self, ui: &mut Ui, crop: &mut Crop, width: f32, aspect: f32, follow: f32) -> Response {
        let aspect = aspect.max(0.1);
        let width = width.min(300.0 * aspect);
        let size = Vec2::new(width, width / aspect);
        let (rect, response) = ui.allocate_exact_size(size, Sense::drag());
        let offset = ui.ctx().data(|data| data.get_temp::<PointerLight>(pointer_light_id())).unwrap_or_default().offset;
        let motion = if response.dragged() { Vec2::ZERO } else { offset * rect.width().min(rect.height()) * follow };
        let image_rect = mapped_rect(rect, self.image_size, *crop, motion, follow * 2.0);
        ui.ctx().data_mut(|data| data.insert_temp(egui::Id::unique("op13::preview-mapping"), image_rect));
        let painter = ui.painter().with_clip_rect(rect);
        painter.image(self.flat_backdrop.id(), image_rect, Rect::from_min_max(egui::Pos2::ZERO, egui::pos2(1.0, 1.0)), Color32::WHITE);
        // Render the same GPU material over the preview's own image mapping.
        // Each glass callback captures its mapping, so restoring the main scene
        // afterwards leaves later product panes aligned with the full wallpaper.
        let swatch = rect.shrink(14.0);
        let p = palette(ui);
        if glass_enabled(ui) {
            let previous_mapping = egui_glass::backdrop_rect(ui.ctx());
            let mut preview = child_at(ui, rect, egui::Layout::top_down(egui::Align::Min), "crop-glass-preview");
            egui_glass::show_backdrop_mapped(&mut preview, image_rect, rect, p.background);
            egui_glass::paint_glass(&mut preview, swatch, &pane_style(ui));
            if let Some(previous_mapping) = previous_mapping { egui_glass::show_backdrop_mapped(ui, previous_mapping, Rect::NOTHING, p.background); }
        } else { painter.rect_filled(swatch, 18.0, p.card); }
        painter.text(swatch.center() + egui::vec2(0.0, -7.0), egui::Align2::CENTER_CENTER, "Aa", FontId::proportional(23.0), p.text);
        painter.text(swatch.center() + egui::vec2(0.0, 16.0), egui::Align2::CENTER_CENTER, "玻璃与对比预览", FontId::proportional(10.0), p.secondary);
        let guide = egui::Stroke::new(0.7, Color32::from_white_alpha(92));
        for fraction in [1.0 / 3.0, 2.0 / 3.0] {
            let x = rect.left() + rect.width() * fraction; let y = rect.top() + rect.height() * fraction;
            painter.line_segment([egui::pos2(x, rect.top()), egui::pos2(x, rect.bottom())], guide);
            painter.line_segment([egui::pos2(rect.left(), y), egui::pos2(rect.right(), y)], guide);
        }
        painter.rect_stroke(rect.shrink(0.5), 12.0, egui::Stroke::new(1.0, p.border), egui::StrokeKind::Inside);
        if response.dragged() {
            let excess = (image_rect.size() - rect.size()) * 0.5;
            let delta = ui.ctx().input(|input| input.pointer.delta());
            if excess.x > 0.5 { crop.x = (crop.x - delta.x / excess.x).clamp(-1.0, 1.0); }
            if excess.y > 0.5 { crop.y = (crop.y - delta.y / excess.y).clamp(-1.0, 1.0); }
        }
        response.on_hover_cursor(egui::CursorIcon::Grab)
    }
}

pub fn mapped_rect(bounds: Rect, image_size: Vec2, crop: Crop, motion: Vec2, overscan: f32) -> Rect {
    let scale = (bounds.width() / image_size.x).max(bounds.height() / image_size.y) * crop.zoom;
    let base_size = image_size * scale;
    let base_excess = ((base_size - bounds.size()) * 0.5).max(Vec2::ZERO);
    let zoom = 1.0 + overscan;
    let size = base_size * zoom;
    let excess = ((size - bounds.size()) * 0.5).max(Vec2::ZERO);
    // Crop refers to the same wallpaper content at every follow strength.
    // Overscan reserves a separate margin for movement even at crop +/-1.
    let offset = (-egui::vec2(crop.x, crop.y) * base_excess * zoom + motion).clamp(-excess, excess);
    Rect::from_center_size(bounds.center() + offset, size)
}

/// Smooth Hermite-interpolated atmospheric scrim without piecewise Mach-band creases.
fn paint_scene_chrome(ui: &Ui, bounds: Rect, color: Color32, strength: f32, boost_midplane: bool) {
    let smooth = |t: f32| { let t = t.clamp(0.0, 1.0); t * t * (3.0 - 2.0 * t) };
    let mid_veil = if boost_midplane { (strength * 0.16).clamp(0.0, 0.22) } else { (strength * 0.04).clamp(0.0, 0.06) };
    let stops = 14usize;
    let mut mesh = egui::epaint::Mesh::default();
    for i in 0..=stops {
        let y = i as f32 / stops as f32;
        let top_falloff = 1.0 - smooth(y / 0.34);
        let bottom_rise = smooth((y - 0.58) / 0.40);
        let alpha = (strength * 0.86 * top_falloff + strength * bottom_rise + mid_veil * (1.0 - top_falloff) * (1.0 - bottom_rise)).clamp(0.0, 1.0);
        let c = Color32::from_rgba_unmultiplied(color.r(), color.g(), color.b(), (255.0 * alpha).round() as u8);
        mesh.colored_vertex(egui::pos2(bounds.left(), bounds.top() + bounds.height() * y), c);
        mesh.colored_vertex(egui::pos2(bounds.right(), bounds.top() + bounds.height() * y), c);
    }
    for band in 0..(stops as u32) {
        let a = band * 2;
        mesh.add_triangle(a, a + 1, a + 2);
        mesh.add_triangle(a + 1, a + 3, a + 2);
    }
    ui.painter().add(egui::Shape::mesh(mesh));
}

#[derive(Clone, Copy)]
struct FrameMaterial { blur: f32, refraction: f32, tint: f32, light: egui::Pos2, height: f32, radius: f32, intensity: f32, roughness: f32, viewer: egui::Pos2, motion: bool }
fn frame_material_id() -> egui::Id { egui::Id::unique("op13::frame-material") }
fn logo_id() -> egui::Id { egui::Id::unique("op13::logo-atlas") }
include!("../assets/logo-pages.rs");

#[derive(serde::Deserialize)]
struct LogoManifest {
    schema: u32,
    atlases: Vec<LogoAtlasPage>,
    frames: usize,
    durations_ms: Vec<u64>,
    total_duration_ms: u64,
    #[serde(rename = "loop")]
    repeat: Option<u32>,
    variants: Vec<LogoVariant>,
}

#[derive(serde::Deserialize)]
struct LogoAtlasPage {
    size: [u32; 2],
}

#[derive(serde::Deserialize)]
struct LogoVariant {
    size_px: u32,
    // Page index, then content pixel edges (left, top, right, bottom).
    rectangles: Vec<[u32; 5]>,
}

#[derive(Clone)]
struct AnimatedLogo {
    textures: Arc<Vec<egui::TextureHandle>>,
    manifest: Arc<LogoManifest>,
}

impl AnimatedLogo {
    fn load(ctx: &egui::Context) -> Result<Self, String> {
        let manifest: LogoManifest = serde_json::from_slice(include_bytes!("../assets/logo-frames.json")).map_err(|error| error.to_string())?;
        let pages: Vec<_> = EMBEDDED_LOGO_PAGES.iter().map(|bytes| {
            image::load_from_memory_with_format(bytes, image::ImageFormat::Png)
                .map(|page| page.to_rgba8()).map_err(|error| error.to_string())
        }).collect::<Result<_, _>>()?;
        let valid = manifest.schema == 3
            && !manifest.atlases.is_empty()
            && manifest.atlases.len() == pages.len()
            && manifest.atlases.iter().zip(&pages).all(|(layout, page)| {
                layout.size == [page.width(), page.height()] && layout.size.iter().all(|size| *size > 0 && *size <= 2048)
            })
            && manifest.frames > 0
            && manifest.durations_ms.len() == manifest.frames
            && manifest.durations_ms.iter().all(|delay| *delay > 0)
            && manifest.durations_ms.iter().sum::<u64>() == manifest.total_duration_ms
            && !manifest.variants.is_empty()
            && manifest.variants.iter().all(|variant| variant.size_px > 0
                && variant.rectangles.len() == manifest.frames
                && variant.rectangles.iter().all(|bounds| {
                    let Some(page) = manifest.atlases.get(bounds[0] as usize) else { return false };
                    bounds[1] < bounds[3] && bounds[2] < bounds[4]
                        && bounds[3] <= page.size[0] && bounds[4] <= page.size[1]
                        && bounds[3] - bounds[1] == variant.size_px && bounds[4] - bounds[2] == variant.size_px
                }));
        if !valid { return Err("embedded logo layout/timing does not match its PNG".into()); }
        let textures = pages.into_iter().enumerate().map(|(index, rgba)| {
            ctx.load_texture(format!("op13::animated-logo-{index}"),
                egui::ColorImage::from_rgba_unmultiplied([rgba.width() as usize, rgba.height() as usize], rgba.as_raw()),
                egui::TextureOptions::LINEAR)
        }).collect();
        Ok(Self { textures: Arc::new(textures), manifest: Arc::new(manifest) })
    }

    fn frame_at(&self, elapsed_ms: u64) -> (usize, Option<Duration>) {
        let cycle = self.manifest.total_duration_ms;
        // NETSCAPE loop 0 means forever; a missing extension plays once.
        // A positive loop value counts repeats after the first traversal.
        let limit = match self.manifest.repeat {
            Some(0) => None,
            Some(repeats) => Some(cycle.saturating_mul(u64::from(repeats) + 1)),
            None => Some(cycle),
        };
        if limit.is_some_and(|limit| elapsed_ms >= limit) { return (self.manifest.frames - 1, None); }
        let mut position = elapsed_ms % cycle;
        for (index, delay) in self.manifest.durations_ms.iter().copied().enumerate() {
            if position < delay { return (index, Some(Duration::from_millis(delay - position))); }
            position -= delay;
        }
        (self.manifest.frames - 1, None)
    }

    fn variant_for(&self, physical_size: u32) -> &LogoVariant {
        // Common 100/125/150/200/300% scales have exact, directly resampled
        // variants. At other scales use the closest larger sprite if present.
        self.manifest.variants.iter().min_by_key(|variant| {
            (u8::from(variant.size_px < physical_size), variant.size_px.abs_diff(physical_size))
        }).expect("validated logo variants")
    }
}

pub fn pane_style(ui: &Ui) -> GlassStyle {
    let s = ui.ctx().data(|data| data.get_temp::<FrameMaterial>(frame_material_id())).unwrap_or(FrameMaterial { blur: 8.0, refraction: 60.0, tint: 0.56, light: egui::pos2(150.0, 80.0), height: 240.0, radius: 110.0, intensity: 0.8, roughness: 0.3, viewer: ui.max_rect().center(), motion: false });
    let p = palette(ui);
    let dark = ui.visuals().dark_mode;
    let tint = p.glass_tint;
    GlassStyle {
        corner_radius: 22.0,
        corner_smoothing: 0.0,
        blur: s.blur,
        refraction: -s.refraction,
        edge_width: 20.0,
        chromatic: 0.0,
        tint: Color32::from_rgba_unmultiplied(tint.r(), tint.g(), tint.b(), (s.tint * 255.0) as u8),
        brightness: if dark { 1.02 } else { 1.01 },
        saturation: 1.04,
        specular: 0.42,
        surface_light: 0.12,
        light_radius: s.radius,
        border: if dark { 0.14 } else { 0.19 },
        shadow: if dark { 0.11 } else { 0.055 },
        shadow_radius: 16.0,
        shadow_offset: 4.0,
        shadow_spread: 0.0,
        light_position: [s.light.x, s.light.y], light_height: s.height, light_intensity: s.intensity,
        roughness: s.roughness, view_position: [s.viewer.x, s.viewer.y], view_height: 0.0,
    }
}

pub struct Pane {
    glass: bool,
    margin: Margin,
    height: f32,
}

impl Pane {
    pub fn new(glass: bool) -> Self {
        Self { glass, margin: Margin::same(16), height: 128.0 }
    }

    pub fn margin(mut self, margin: impl Into<Margin>) -> Self {
        self.margin = margin.into();
        self
    }

    pub fn height(mut self, height: f32) -> Self { self.height = height.max(1.0); self }

    pub fn show<R>(self, ui: &mut Ui, add_contents: impl FnOnce(&mut Ui) -> R) -> egui::InnerResponse<R> {
        // Reserve the actual pane rectangle first. Child min_rect can never move the
        // next column or consume another card's height, even inside a scroll area.
        let (rect, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), self.height), Sense::hover());
        let p = palette(ui);
        let dark = ui.visuals().dark_mode;
        if self.glass && glass_enabled(ui) {
            // The shader's rounded mask also draws the rim. A separate egui
            // outline lands on a different pixel grid at fractional DPI.
            egui_glass::paint_glass(ui, rect, &pane_style(ui));
        } else {
            ui.painter().add(egui::epaint::Shadow { offset: [0, 5], blur: 18, spread: 0, color: Color32::from_black_alpha(if dark { 38 } else { 14 }) }.as_shape(rect, egui::CornerRadius::same(20)));
            ui.painter().rect(rect, 20.0, p.card, egui::Stroke::new(1.0, p.border.gamma_multiply(if dark { 0.82 } else { 0.9 })), egui::StrokeKind::Inside);
            if rect.width() > 48.0 {
                ui.painter().line_segment(
                    [egui::pos2(rect.left() + 20.0, rect.top() + 0.8), egui::pos2(rect.right() - 20.0, rect.top() + 0.8)],
                    egui::Stroke::new(0.8, Color32::from_white_alpha(if dark { 18 } else { 160 })),
                );
            }
        }
        let inner_rect = Rect::from_min_max(rect.min + egui::vec2(self.margin.left as f32, self.margin.top as f32), rect.max - egui::vec2(self.margin.right as f32, self.margin.bottom as f32));
        let mut content = child_at(ui, inner_rect, egui::Layout::top_down(egui::Align::Min), response.id);
        if self.glass && glass_enabled(ui) {
            // Nested fields belong to the same illuminated plate. Keep their
            // tint translucent so opaque widget fills cannot cut a rectangular
            // hole in the outer pane's point-light response.
            let overlay = Color32::from_rgba_unmultiplied(p.field.r(), p.field.g(), p.field.b(), if dark { 58 } else { 88 });
            content.style_mut().visuals.text_edit_bg_color = Some(overlay);
        }
        let inner = add_contents(&mut content);
        egui::InnerResponse::new(inner, response)
    }
}

pub fn surface_overlay(ui: &Ui, color: Color32) -> Color32 {
    if glass_enabled(ui) {
        let alpha = if ui.visuals().dark_mode { 58 } else { 88 };
        Color32::from_rgba_unmultiplied(color.r(), color.g(), color.b(), alpha)
    } else {
        color
    }
}

/// An exact rectangle whose contents do not allocate additional parent space.
pub fn child_at(ui: &mut Ui, rect: Rect, layout: egui::Layout, salt: impl egui::AsIdSalt) -> Ui {
    let mut child = ui.new_child(egui::UiBuilder::new().id_salt(salt).max_rect(rect).layout(layout));
    child.set_clip_rect(ui.clip_rect().intersect(rect));
    child
}

/// Positions a column or card slot at `rect` while preserving the parent's `clip_rect`
/// so rounded card drop shadows and capsule strokes are never guillotined to a sharp box.
pub fn layout_child_at(ui: &mut Ui, rect: Rect, layout: egui::Layout, salt: impl egui::AsIdSalt) -> Ui {
    let mut child = ui.new_child(egui::UiBuilder::new().id_salt(salt).max_rect(rect).layout(layout));
    child.set_clip_rect(ui.clip_rect());
    child
}

pub fn fixed_row<R>(ui: &mut Ui, height: f32, add_contents: impl FnOnce(&mut Ui) -> R) -> R {
    let (rect, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), height), Sense::hover());
    let mut row = ui.new_child(egui::UiBuilder::new().id_salt(response.id).max_rect(rect).layout(egui::Layout::left_to_right(egui::Align::Center)));
    row.set_clip_rect(ui.clip_rect().intersect(rect.expand2(egui::vec2(2.0, 4.0))));
    add_contents(&mut row)
}

pub struct SwatchInteraction {
    pub select: bool,
    pub reset: bool,
}

/// A compact native preview of the preset's surfaces and accent, with an inline
/// corner reset action that eliminates stacked full-width button clutter.
pub fn theme_swatch(ui: &mut Ui, preset: ThemePreset, selected: bool, customized: bool, dark: bool, width: f32) -> SwatchInteraction {
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 80.0), Sense::click());
    let reset_rect = Rect::from_min_max(
        egui::pos2(rect.right() - 42.0, rect.bottom() - 24.0),
        egui::pos2(rect.right() - 6.0, rect.bottom() - 5.0),
    );
    let mut reset_ui = child_at(ui, reset_rect, egui::Layout::left_to_right(egui::Align::Center), (preset.key(), "inline-reset"));
    let (_, reset_response) = reset_ui.allocate_exact_size(reset_rect.size(), Sense::click());
    let reset_hover = ui.ctx().animate_bool_with_time(reset_response.id.with("hover"), reset_response.hovered(), ui.style().animation_time.min(0.14));

    let p = Palette::for_preset(preset, dark);
    let current = palette(ui);
    let hover = ui.ctx().animate_bool_with_time(response.id.with("hover"), response.hovered() && !reset_response.hovered(), ui.style().animation_time.min(0.14));
    let edge = if selected { current.accent } else if hover > 0.0 { mix_color(current.border, p.accent, hover * 0.85) } else { current.border.gamma_multiply(0.85) };
    let painter = ui.painter();
    let card_rect = rect.shrink(0.5);
    painter.rect(card_rect, 12.0, p.background, egui::Stroke::new(if selected { 1.8 } else { 1.0 + 0.3 * hover }, edge), egui::StrokeKind::Inside);
    let pane = Rect::from_min_max(rect.min + egui::vec2(7.0, 7.0), egui::pos2(rect.right() - 7.0, rect.top() + 41.0));
    painter.rect(pane, 7.0, p.card, egui::Stroke::new(0.7, p.border.gamma_multiply(0.85)), egui::StrokeKind::Inside);
    painter.rect_filled(Rect::from_min_size(pane.min + egui::vec2(7.0, 8.0), egui::vec2((pane.width() * 0.44).min(48.0), 3.0)), 1.5, p.text);
    painter.rect_filled(Rect::from_min_size(pane.min + egui::vec2(7.0, 15.0), egui::vec2((pane.width() * 0.30).min(34.0), 2.0)), 1.0, p.muted);
    let button = Rect::from_min_size(egui::pos2(pane.right() - 29.0, pane.top() + 9.0), egui::vec2(22.0, 13.0));
    painter.rect_filled(button, 6.5, p.accent_fill);

    painter.text(rect.min + egui::vec2(9.0, 52.0), egui::Align2::LEFT_CENTER, preset.label(), FontId::proportional(12.0), p.text);
    let desc_clip = Rect::from_min_max(egui::pos2(rect.left() + 8.0, rect.top() + 59.0), egui::pos2(reset_rect.left() - 3.0, rect.bottom() - 2.0));
    painter.with_clip_rect(desc_clip).text(rect.min + egui::vec2(9.0, 67.0), egui::Align2::LEFT_CENTER, preset.description(), FontId::proportional(9.5), p.secondary);

    if selected {
        let badge_c = egui::pos2(rect.right() - 14.0, rect.top() + 49.0);
        painter.circle_filled(badge_c, 5.2, p.accent_fill);
        painter.line_segment([badge_c + egui::vec2(-2.3, 0.0), badge_c + egui::vec2(-0.6, 1.8)], egui::Stroke::new(1.15, Color32::WHITE));
        painter.line_segment([badge_c + egui::vec2(-0.6, 1.8), badge_c + egui::vec2(2.4, -1.6)], egui::Stroke::new(1.15, Color32::WHITE));
    } else if customized {
        painter.circle_filled(egui::pos2(rect.right() - 13.0, rect.top() + 49.0), 3.0, p.accent);
    }

    // Inline corner reset micro-pill: subtle when at default, accented when customized or hovered.
    let reset_bg = if customized || reset_hover > 0.0 {
        mix_color(p.card, p.accent, 0.14 + reset_hover * 0.12)
    } else {
        Color32::from_rgba_unmultiplied(p.card.r(), p.card.g(), p.card.b(), if dark { 145 } else { 185 })
    };
    let reset_stroke = if customized || reset_hover > 0.0 {
        egui::Stroke::new(0.85, mix_color(p.border, p.accent, 0.55 + reset_hover * 0.4))
    } else {
        egui::Stroke::new(0.65, p.border.gamma_multiply(0.65 + hover * 0.25))
    };
    let reset_fg = if customized || reset_hover > 0.0 { p.accent } else { p.secondary };
    painter.rect(reset_rect, 9.0, reset_bg, reset_stroke, egui::StrokeKind::Inside);
    painter.text(reset_rect.center(), egui::Align2::CENTER_CENTER, "重置", FontId::proportional(9.5), reset_fg);

    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, format!("{}主题{}", preset.label(), if selected { "，已选择" } else { "" })));
    reset_response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, format!("恢复{}主题默认", preset.label())));

    let reset_clicked = reset_response.clicked();
    let select_clicked = response.clicked() && !reset_clicked && !reset_response.hovered();

    let _ = reset_response
        .on_hover_cursor(egui::CursorIcon::PointingHand)
        .on_hover_text(format!("恢复{}的浅色与深色默认壁纸及构图（不影响其他主题）", preset.label()));
    let _ = response
        .on_hover_cursor(egui::CursorIcon::PointingHand)
        .on_hover_text(format!("{} · {}\n支持自由切换明暗和本地壁纸{}", preset.label(), preset.description(), if customized { "\n已自定义壁纸或构图" } else { "" }));

    SwatchInteraction { select: select_clicked, reset: reset_clicked }
}

/// Crisp vector sun (light mode) or crescent moon (dark mode) indicator glyph
/// compatible with translucent Liquid Glass surfaces.
pub fn paint_mode_glyph(painter: &egui::Painter, center: egui::Pos2, dark: bool, color: Color32) {
    let stroke = egui::Stroke::new(1.25, color);
    if dark {
        // Outer crescent arc + inner concave arc (no background-color punch-out needed).
        let outer_r = 4.5_f32;
        let inner_c = center + egui::vec2(2.2, -1.6);
        let inner_r = 3.9_f32;
        let mut pts = Vec::with_capacity(14);
        for i in 0..=8 {
            let a = 0.65 + (i as f32 / 8.0) * 4.25;
            pts.push(center + egui::vec2(a.cos(), a.sin()) * outer_r);
        }
        for i in (0..=6).rev() {
            let a = 1.15 + (i as f32 / 6.0) * 3.15;
            pts.push(inner_c + egui::vec2(a.cos(), a.sin()) * inner_r);
        }
        if let Some(&first) = pts.first() {
            pts.push(first);
        }
        painter.add(egui::Shape::line(pts, stroke));
    } else {
        painter.circle_stroke(center, 2.5, stroke);
        for i in 0..8 {
            let angle = i as f32 * std::f32::consts::FRAC_PI_4;
            let dir = egui::vec2(angle.cos(), angle.sin());
            painter.line_segment([center + dir * 4.0, center + dir * 5.6], stroke);
        }
    }
}

#[derive(Clone, Copy)]
struct PointerLight {
    center: egui::Pos2,
    offset: Vec2,
    alpha: f32,
    initialized: bool,
}

impl Default for PointerLight {
    fn default() -> Self { Self { center: egui::Pos2::ZERO, offset: Vec2::ZERO, alpha: 0.0, initialized: false } }
}

fn pointer_light_id() -> egui::Id { egui::Id::unique("op13::pointer-light") }
fn sampled_pointer_id() -> egui::Id { egui::Id::unique("op13::sampled-pointer") }

fn sampled_pointer(ctx: &egui::Context) -> Option<egui::Pos2> {
    ctx.data(|data| data.get_temp::<Option<egui::Pos2>>(sampled_pointer_id())).unwrap_or_else(|| ctx.pointer_hover_pos())
}

#[cfg(windows)]
fn desktop_cursor_position() -> Option<[i32; 2]> {
    #[repr(C)]
    struct Point { x: i32, y: i32 }
    #[link(name = "user32")]
    extern "system" { fn GetCursorPos(point: *mut Point) -> i32; }
    let mut point = Point { x: 0, y: 0 };
    // Safety: POINT is the Win32 two-LONG layout and the pointer remains live.
    unsafe { (GetCursorPos(&mut point) != 0).then_some([point.x, point.y]) }
}

fn update_pointer_light(ui: &Ui, enabled: bool) -> PointerLight {
    let id = pointer_light_id();
    let mut light = ui.ctx().data(|data| data.get_temp::<PointerLight>(id)).unwrap_or_default();
    let pointer = enabled.then(|| sampled_pointer(ui.ctx())).flatten().filter(|point| ui.max_rect().contains(*point));
    let dt = ui.ctx().input(|input| input.stable_dt).clamp(0.001, 0.05);
    let bounds = ui.max_rect();
    if let Some(pointer) = pointer {
        // The point source belongs directly above the cursor. Only the scene's
        // parallax and the light's radiance ease over time; positional easing
        // makes a moving pointer look misregistered even with correct GPU units.
        light.center = pointer;
        light.initialized = true;
        light.alpha = (light.alpha + dt / 0.2).min(1.0);
        if light.alpha < 1.0 { ui.ctx().request_repaint_after(Duration::from_millis(16)); }
    } else {
        light.alpha = if enabled { (light.alpha - dt / 0.5).max(0.0) } else { 0.0 };
        // Leave the source at its last real cursor position while it fades.
        // An ambient source must never replace a pointer which left the window.
        if light.alpha > 0.0 { ui.ctx().request_repaint_after(Duration::from_millis(16)); }
    }
    let target_offset = pointer.map(|point| ((point - bounds.center()) / (bounds.size() * 0.5)).clamp(Vec2::splat(-1.0), Vec2::splat(1.0))).unwrap_or(Vec2::ZERO);
    light.offset = if enabled { light.offset + (target_offset - light.offset) * (1.0 - (-dt / 0.14).exp()) } else { Vec2::ZERO };
    if (light.offset - target_offset).length() > 0.001 && enabled { ui.ctx().request_repaint_after(Duration::from_millis(16)); }
    ui.ctx().data_mut(|data| data.insert_temp(id, light));
    light
}

pub fn opaque_pane(ctx: &egui::Context, margin: impl Into<Margin>) -> egui::Frame {
    let p = context_palette(ctx);
    let dark = ctx.theme() == egui::Theme::Dark;
    egui::Frame::new()
        .fill(p.card)
        .corner_radius(22)
        .stroke(egui::Stroke::new(1.0, p.border.gamma_multiply(if dark { 0.85 } else { 0.95 })))
        .inner_margin(margin)
        .shadow(egui::epaint::Shadow { offset: [0, 8], blur: 24, spread: 0, color: Color32::from_black_alpha(if dark { 55 } else { 24 }) })
}

pub struct ActionButton<'a> {
    text: &'a str,
    width: f32,
    primary: bool,
    danger: bool,
}

impl<'a> ActionButton<'a> {
    pub fn new(text: &'a str, width: f32, primary: bool, danger: bool) -> Self {
        Self { text, width, primary, danger }
    }
}

impl egui::Widget for ActionButton<'_> {
    fn ui(self, ui: &mut Ui) -> Response {
        let p = palette(ui);
        let dark = ui.visuals().dark_mode;
        let enabled = ui.is_enabled();
        let color = if !enabled {
            p.muted.gamma_multiply(0.75)
        } else if self.danger {
            p.error
        } else if self.primary {
            Color32::WHITE
        } else {
            mix_color(p.text, p.accent, if dark { 0.38 } else { 0.52 })
        };
        if glass_enabled(ui) {
            let mut style = GlassStyle {
                blur: 8.0,
                refraction: -20.0,
                edge_width: 11.0,
                chromatic: 0.0,
                tint: {
                    let base = if self.primary {
                        p.accent_fill
                    } else if self.danger {
                        mix_color(p.card, p.error, if dark { 0.16 } else { 0.11 })
                    } else {
                        mix_color(p.card, p.accent, if dark { 0.12 } else { 0.06 })
                    };
                    let alpha = if self.primary { 248 } else if dark { 205 } else { 224 };
                    Color32::from_rgba_unmultiplied(base.r(), base.g(), base.b(), alpha)
                },
                brightness: 1.0,
                saturation: 1.02,
                specular: if self.primary { 0.20 } else { 0.12 },
                border: if self.primary { 0.18 } else { 0.16 },
                shadow: if self.primary { 0.11 } else { 0.035 },
                shadow_radius: 10.0,
                shadow_offset: 2.5,
                ..pane_style(ui)
            }.capsule();
            if !enabled {
                style.tint = Color32::from_rgba_unmultiplied(p.card.r(), p.card.g(), p.card.b(), if dark { 86 } else { 124 });
                style.specular = 0.02;
                style.border = 0.05;
                style.shadow = 0.0;
            }
            let label = if self.primary {
                RichText::new(self.text).size(13.5).strong().color(color)
            } else {
                RichText::new(self.text).size(13.0).color(color)
            };
            let response = egui_glass::GlassButton::new(label)
                .style(style)
                .min_size(Vec2::new(self.width, 40.0))
                .text_color(color)
                .animate(ui.style().animation_time > 0.0)
                .show(ui);
            if enabled { response.on_hover_cursor(egui::CursorIcon::PointingHand) } else { response }
        } else {
            let fill = if !enabled {
                mix_color(p.background, p.card, 0.55)
            } else if self.primary {
                p.accent_fill
            } else if self.danger {
                p.tonal_fill(p.error, dark, false)
            } else {
                mix_color(p.card, p.accent, if dark { 0.10 } else { 0.05 })
            };
            let stroke = if !enabled {
                egui::Stroke::new(0.8, p.border.gamma_multiply(0.4))
            } else if self.danger {
                egui::Stroke::new(1.0, p.tonal_stroke(p.error, dark))
            } else if self.primary {
                egui::Stroke::new(1.0, p.accent.gamma_multiply(0.65))
            } else {
                egui::Stroke::new(1.0, p.border.gamma_multiply(0.9))
            };
            let label = if self.primary {
                RichText::new(self.text).size(13.5).strong().color(color)
            } else {
                RichText::new(self.text).size(13.0).color(color)
            };
            let response = ui.add(egui::Button::new(label)
                .corner_radius(100)
                .min_size(Vec2::new(self.width, 40.0))
                .fill(fill)
                .stroke(stroke));
            if enabled { response.on_hover_cursor(egui::CursorIcon::PointingHand) } else { response }
        }
    }
}

/// Native window buttons use a wide hit region and restrained custom glyphs.
pub fn window_control(ui: &mut Ui, kind: u8, maximized: bool) -> Response {
    let p = palette(ui);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(44.0, 34.0), Sense::click());
    let amount = ui.ctx().animate_bool_with_time(response.id.with("hover"), response.hovered(), ui.style().animation_time.min(0.14));
    let pressed = response.is_pointer_button_down_on();
    let fill = if kind == 2 { p.error.gamma_multiply(0.38) } else { p.hover };
    if amount > 0.0 { ui.painter().rect_filled(rect.shrink2(Vec2::new(4.0, 4.0)), 8.0, fill.gamma_multiply(amount * if pressed { 1.0 } else { 0.65 })); }
    let center = rect.center();
    let stroke = egui::Stroke::new(1.2, if response.hovered() { p.text } else { p.secondary });
    match kind {
        0 => { ui.painter().line_segment([center + egui::vec2(-4.5, 2.5), center + egui::vec2(4.5, 2.5)], stroke); }
        1 if maximized => {
            ui.painter().rect_stroke(Rect::from_center_size(center + egui::vec2(1.5, -1.5), Vec2::splat(7.6)), 1.2, stroke, egui::StrokeKind::Inside);
            ui.painter().rect_filled(Rect::from_center_size(center + egui::vec2(-1.5, 1.5), Vec2::splat(7.6)), 1.2, p.background);
            ui.painter().rect_stroke(Rect::from_center_size(center + egui::vec2(-1.5, 1.5), Vec2::splat(7.6)), 1.2, stroke, egui::StrokeKind::Inside);
        }
        1 => { ui.painter().rect_stroke(Rect::from_center_size(center, Vec2::splat(9.5)), 1.5, stroke, egui::StrokeKind::Inside); }
        _ => {
            ui.painter().line_segment([center + egui::vec2(-4.2, -4.2), center + egui::vec2(4.2, 4.2)], stroke);
            ui.painter().line_segment([center + egui::vec2(4.2, -4.2), center + egui::vec2(-4.2, 4.2)], stroke);
        }
    }
    let label = match kind { 0 => "最小化", 1 if maximized => "还原窗口", 1 => "最大化", _ => "关闭窗口" };
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, label));
    response.on_hover_text(label)
}

pub fn app_mark(ui: &mut Ui, size: f32) {
    let (rect, _) = ui.allocate_exact_size(Vec2::splat(size), Sense::hover());
    if let Some(logo) = ui.ctx().data(|data| data.get_temp::<AnimatedLogo>(logo_id())) {
        let motion = ui.ctx().data(|data| data.get_temp::<FrameMaterial>(frame_material_id())).is_some_and(|material| material.motion);
        let elapsed_ms = (ui.ctx().input(|input| input.time).max(0.0) * 1_000.0) as u64;
        let (frame, repaint) = if motion { logo.frame_at(elapsed_ms) } else { (0, None) };
        let scale = ui.ctx().pixels_per_point();
        let physical_size = (size * scale).round().max(1.0) as u32;
        let variant = logo.variant_for(physical_size);
        let paged = variant.rectangles[frame];
        let page_index = paged[0] as usize;
        let bounds = [paged[1], paged[2], paged[3], paged[4]];
        let atlas = logo.manifest.atlases[page_index].size;
        let uv = Rect::from_min_max(
            egui::pos2(bounds[0] as f32 / atlas[0] as f32, bounds[1] as f32 / atlas[1] as f32),
            egui::pos2(bounds[2] as f32 / atlas[0] as f32, bounds[3] as f32 / atlas[1] as f32));
        let draw_size = Vec2::splat(physical_size as f32 / scale);
        let origin = rect.center() - draw_size * 0.5;
        let origin = egui::pos2((origin.x * scale).round() / scale, (origin.y * scale).round() / scale);
        let draw_rect = Rect::from_min_size(origin, draw_size);
        // UVs describe pixel edges, not inset pixel centers. With integer
        // physical bounds and an exact-size variant, each raster fragment
        // center lands on the corresponding source texel center. The four
        // transparent gutter texels isolate linear filtering at other scales.
        ui.painter().image(logo.textures[page_index].id(), draw_rect, uv, Color32::WHITE);
        if std::env::var_os("OP13_UI_CAPTURE_DIR").is_some() {
            let physical_rect = [draw_rect.min.x * scale, draw_rect.min.y * scale, draw_rect.max.x * scale, draw_rect.max.y * scale];
            let qa = serde_json::json!({
                "frame": frame, "elapsed_ms": elapsed_ms, "motion": motion,
                "frame_delay_ms": logo.manifest.durations_ms[frame],
                "next_repaint_ms": repaint.map(|delay| delay.as_millis() as u64),
                "logical_size": size, "pixels_per_point": scale,
                "physical_size": physical_size, "variant_size_px": variant.size_px,
                "exact_variant": physical_size == variant.size_px,
                "rect_logical": [draw_rect.min.x, draw_rect.min.y, draw_rect.max.x, draw_rect.max.y],
                "rect_physical": physical_rect,
                "pixel_alignment_error": physical_rect.map(|coordinate| (coordinate - coordinate.round()).abs()),
                "atlas_size": atlas, "atlas_content_rect": bounds, "atlas_page": page_index,
                "restoration": "waifu2x CUnet 2x / eight-way TTA / opaque bounded luma detail",
                "uv": [uv.min.x, uv.min.y, uv.max.x, uv.max.y],
            });
            ui.ctx().data_mut(|data| data.insert_temp(egui::Id::unique("op13::logo-qa"), qa));
        }
        if let Some(delay) = repaint { ui.ctx().request_repaint_after(delay); }
    }
}

fn bell(value: f32, spread: f32) -> f32 {
    (-value * value / spread).exp()
}

/// Procedural panoramas are generated only when a family is first selected.
fn backdrop_scene(preset: ThemePreset, dark: bool) -> egui::ColorImage {
    use ThemePreset::*;
    if preset == Cloud { return cloud_backdrop(dark); }
    let size = [1_600, 1_000];
    if preset == Oled && dark { return egui::ColorImage::filled(size, Color32::BLACK); }
    let (base, first, second, ridge): ([f32; 3], [f32; 3], [f32; 3], [f32; 3]) = match (preset, dark) {
        (Porcelain, false) => ([241.0, 238.0, 231.0], [210.0, 216.0, 219.0], [232.0, 219.0, 202.0], [255.0, 254.0, 248.0]),
        (Porcelain, true) => ([18.0, 20.0, 23.0], [47.0, 52.0, 60.0], [39.0, 36.0, 35.0], [71.0, 77.0, 85.0]),
        (Amethyst, false) => ([236.0, 229.0, 249.0], [183.0, 157.0, 222.0], [214.0, 182.0, 228.0], [250.0, 240.0, 255.0]),
        (Amethyst, true) => ([13.0, 6.0, 25.0], [78.0, 37.0, 122.0], [38.0, 19.0, 72.0], [115.0, 65.0, 171.0]),
        (Oled, false) => ([238.0, 239.0, 241.0], [198.0, 202.0, 209.0], [218.0, 220.0, 225.0], [255.0, 255.0, 255.0]),
        (Aurora, false) => ([222.0, 244.0, 238.0], [128.0, 213.0, 192.0], [179.0, 193.0, 237.0], [231.0, 255.0, 244.0]),
        (Aurora, true) => ([4.0, 21.0, 28.0], [17.0, 92.0, 79.0], [34.0, 39.0, 85.0], [51.0, 149.0, 120.0]),
        (Rose, false) => ([252.0, 234.0, 239.0], [231.0, 167.0, 189.0], [226.0, 194.0, 220.0], [255.0, 244.0, 239.0]),
        (Rose, true) => ([28.0, 10.0, 22.0], [95.0, 37.0, 66.0], [65.0, 28.0, 79.0], [137.0, 65.0, 94.0]),
        (Amber, false) => ([250.0, 239.0, 219.0], [227.0, 189.0, 120.0], [238.0, 208.0, 170.0], [255.0, 250.0, 227.0]),
        (Amber, true) => ([24.0, 16.0, 7.0], [103.0, 57.0, 21.0], [59.0, 33.0, 21.0], [156.0, 96.0, 38.0]),
        (Ocean, false) => ([223.0, 240.0, 251.0], [142.0, 194.0, 220.0], [173.0, 200.0, 231.0], [236.0, 252.0, 255.0]),
        (Ocean, true) => ([4.0, 15.0, 31.0], [15.0, 56.0, 98.0], [28.0, 43.0, 81.0], [43.0, 107.0, 158.0]),
        _ => unreachable!("Cloud and dark OLED backgrounds are handled above"),
    };
    let phase = match preset { Porcelain => 0.7, Amethyst => 1.6, Oled => 0.4, Aurora => 2.5, Rose => 1.1, Amber => 2.0, Ocean => 3.2, Cloud => 0.0 };
    // These terms depend on just one axis. Keep the pixel formula unchanged.
    let xs: Vec<_> = (0..size[0]).map(|x| {
        let u = x as f32 / size[0] as f32;
        (0.27 + u * 0.32 + (u * 4.4 + phase).sin() * 0.08,
         0.83 - u * 0.12 + (u * 4.1 - phase).sin() * 0.055,
         bell(u - 0.12, 0.25), bell(u - 0.90, 0.20))
    }).collect();
    let mut pixels = Vec::with_capacity(size[0] * size[1]);
    for y in 0..size[1] {
        let v = y as f32 / size[1] as f32;
        let ay = bell(v - 0.49, 0.30);
        let by = bell(v - 0.53, 0.25);
        for (x, &(wave, lower, ax, bx)) in xs.iter().enumerate() {
            let bloom_a = ax * ay;
            let bloom_b = bx * by;
            let satin = bell(v - wave, 0.0060) * 0.57;
            let pearl = bell(v - lower, 0.0037) * 0.32;
            let seam = bell(v - wave + 0.074, 0.00031);
            let hash = ((x as u32).wrapping_mul(1_664_525) ^ (y as u32).wrapping_mul(1_013_904_223)).wrapping_mul(747_796_405);
            let grain = ((hash >> 27) as f32 / 31.0 - 0.5) * if dark { 0.42 } else { 0.68 };
            let mut rgb = [0; 3];
            for channel in 0..3 {
                let mut value = base[channel] + (first[channel] - base[channel]) * bloom_a * 0.86;
                value += (second[channel] - base[channel]) * bloom_b * 0.82;
                value += (ridge[channel] - value) * (satin + pearl).min(0.78);
                value -= seam * if dark { 4.0 } else { 10.0 };
                rgb[channel] = (value + grain).clamp(0.0, 255.0).round() as u8;
            }
            pixels.push(Color32::from_rgb(rgb[0], rgb[1], rgb[2]));
        }
    }
    egui::ColorImage::new(size, pixels)
}

/// The original cloud scene is retained for older appearance files.
fn cloud_backdrop(dark: bool) -> egui::ColorImage {
    let size = [1_600, 1_000];
    let mut pixels = Vec::with_capacity(size[0] * size[1]);
    for y in 0..size[1] {
        let v = y as f32 / size[1] as f32;
        for x in 0..size[0] {
            let u = x as f32 / size[0] as f32;
            let blue = bell(u - 0.14, 0.1) * bell(v - 0.48, 0.2);
            let lavender = bell(u - 0.92, 0.12) * bell(v - 0.63, 0.28);
            let daylight = bell(u - 0.57, 0.12) * bell(v + 0.05, 0.24);
            let diagonal = bell(v - 0.44 - (u - 0.4) * 0.65, 0.007) * bell(u - 0.52, 0.45);
            let haze = bell(v - 0.95 + (u - 0.3) * 0.2, 0.08);
            // Two soft-edged satin forms cross pane boundaries, making edge
            // refraction visible without dark rings or high-frequency clutter.
            let wave_a = 0.30 + 0.075 * (u * 4.2 + 0.2).sin() + u * 0.22;
            let wave_b = 0.73 + 0.045 * (u * 5.0 - 0.8).sin() - u * 0.09;
            let satin = bell(v - wave_a, 0.0019);
            let satin_edge = bell(v - wave_a + 0.048, 0.0001);
            let pearl = bell(v - wave_b, 0.0022);
            let pearl_edge = bell(v - wave_b - 0.058, 0.00018);
            // Tiny deterministic grain breaks bands in the soft daylight gradients.
            let hash = ((x as u32).wrapping_mul(1_664_525) ^ (y as u32).wrapping_mul(1_013_904_223)).wrapping_mul(747_796_405);
            let grain = ((hash >> 27) as f32 / 31.0 - 0.5) * 0.7;
            let r = 220.0 - blue * 64.0 - lavender * 16.0 + daylight * 25.0 + diagonal * 16.0 - haze * 8.0 + satin * 19.0 - satin_edge * 20.0 + pearl * 19.0 - pearl_edge * 13.0 + grain;
            let g = 229.0 - blue * 23.0 - lavender * 33.0 + daylight * 21.0 + diagonal * 11.0 - haze * 10.0 + satin * 17.0 - satin_edge * 15.0 + pearl * 12.0 - pearl_edge * 8.0 + grain;
            let b = 244.0 - blue * 2.0 - lavender * 4.0 + daylight * 8.0 + diagonal * 6.0 - haze * 6.0 + satin * 6.0 - satin_edge * 5.0 + pearl * 8.0 - pearl_edge * 4.0 + grain;
            let rgb = if dark { [18.0 + (r - 190.0) * 0.24, 27.0 + (g - 200.0) * 0.32, 43.0 + (b - 210.0) * 0.44] } else { [r, g, b] };
            pixels.push(Color32::from_rgb(rgb[0].clamp(0.0, 255.0) as u8, rgb[1].clamp(0.0, 255.0) as u8, rgb[2].clamp(0.0, 255.0) as u8));
        }
    }
    egui::ColorImage::new(size, pixels)
}

/// Fit the initial viewport to its monitor. Work-area values are physical pixels.
pub fn fit_initial_window(cc: &eframe::CreationContext<'_>, zoom: f32) {
    let Some(window) = cc.winit_window() else { return };
    let Some(monitor) = window.current_monitor() else { return };
    let scale = window.scale_factor() as f32;
    let mut available = egui::vec2(monitor.size().width as f32, monitor.size().height as f32);
    let mut position = egui::pos2(monitor.position().x as f32, monitor.position().y as f32);
    #[cfg(windows)]
    if let Some(area) = monitor_work_area(monitor.position().x, monitor.position().y) {
        available = egui::vec2((area[2] - area[0]) as f32, (area[3] - area[1]) as f32);
        position = egui::pos2(area[0] as f32, area[1] as f32);
    }
    let logical = available / scale;
    let mut target = egui::vec2(1_320.0_f32.min(logical.x - 48.0), 740.0_f32.min(logical.y - 48.0));
    target.x = target.x.max(700.0).min(logical.x);
    target.y = target.y.max(500.0).min(logical.y);
    if let Ok(test_size) = std::env::var("OP13_UI_TEST_SIZE") {
        if let Some((width, height)) = test_size.split_once('x') {
            if let (Ok(width), Ok(height)) = (width.parse::<f32>(), height.parse::<f32>()) {
                if width.is_finite() && height.is_finite() && width >= 500.0 && height >= 400.0 {
                    target = egui::vec2(width, height).min(logical);
                }
            }
        }
    }
    let top_left = position / scale + (logical - target) * 0.5;
    // Viewport commands are UI points. Keep the same native physical size when
    // zoom reduces available UI points; set_zoom_factor takes effect next pass.
    cc.egui_ctx.send_viewport_cmd(egui::ViewportCommand::MinInnerSize(egui::vec2(700.0, 500.0) / zoom));
    cc.egui_ctx.send_viewport_cmd(egui::ViewportCommand::InnerSize(target / zoom));
    cc.egui_ctx.send_viewport_cmd(egui::ViewportCommand::OuterPosition(top_left / zoom));
}


#[cfg(windows)]
fn monitor_work_area(x: i32, y: i32) -> Option<[i32; 4]> {
    #[repr(C)]
    struct Point { x: i32, y: i32 }
    #[repr(C)]
    struct MonitorInfo { size: u32, monitor: [i32; 4], work: [i32; 4], flags: u32 }
    #[link(name = "user32")]
    extern "system" {
        fn MonitorFromPoint(point: Point, flags: u32) -> isize;
        fn GetMonitorInfoW(monitor: isize, info: *mut MonitorInfo) -> i32;
    }
    // Safety: these declarations match the Win32 ABI; the initialized structure
    // stays live until GetMonitorInfoW returns and has the required cbSize value.
    unsafe {
        let monitor = MonitorFromPoint(Point { x: x + 1, y: y + 1 }, 2);
        let mut info = MonitorInfo { size: std::mem::size_of::<MonitorInfo>() as u32, monitor: [0; 4], work: [0; 4], flags: 0 };
        (monitor != 0 && GetMonitorInfoW(monitor, &mut info) != 0).then_some(info.work)
    }
}

/// Hidden, opt-in framebuffer evidence. Every file identifies the actual state,
/// logical/physical size, zoom, and renderer of the frame that was requested.
pub struct CaptureRecorder {
    directory: Option<PathBuf>,
    signature: String,
    changed: Instant,
    captured: bool,
    serial: u32,
    pending: Arc<AtomicUsize>,
}

impl CaptureRecorder {
    pub fn new() -> Self {
        let directory = std::env::var_os("OP13_UI_CAPTURE_DIR").map(PathBuf::from).filter(|path| {
            if let Err(error) = std::fs::create_dir_all(path) { eprintln!("UI capture directory unavailable: {error}"); false } else { true }
        });
        Self { directory, signature: String::new(), changed: Instant::now(), captured: false, serial: 0, pending: Arc::new(AtomicUsize::new(0)) }
    }

    pub fn pending(&self) -> bool {
        self.pending.load(Ordering::Acquire) > 0
    }

    pub fn enabled(&self) -> bool {
        self.directory.is_some()
    }

    pub fn update(&mut self, ctx: &egui::Context, state: &str, mut metadata: serde_json::Value) {
        let Some(directory) = self.directory.as_ref() else { return };
        let rect = ctx.viewport_rect();
        let pointer = sampled_pointer(ctx);
        let signature = format!("{state}/{:.0}x{:.0}/{:.3}/{}/{}/{}/{}/{}/{}/{}/{}/{pointer:?}", rect.width(), rect.height(), ctx.zoom_factor(), metadata["glass"], metadata["advanced_open"], metadata["motion"], metadata["background_revision"], metadata["close_dialog"], metadata["theme"], metadata["appearance_open"], metadata["crop"]);
        if self.signature != signature {
            self.signature = signature;
            self.changed = Instant::now();
            self.captured = false;
        }
        if self.captured || self.changed.elapsed() < Duration::from_millis(700) { return }
        self.captured = true;
        self.serial += 1;
        let name = format!("gui-{:03}-{state}-{:.0}x{:.0}-z{:.0}", self.serial, rect.width(), rect.height(), ctx.zoom_factor() * 100.0);
        let image_path = directory.join(format!("{name}.png"));
        let metadata_path = directory.join(format!("{name}.json"));
        metadata["logical_size"] = serde_json::json!([rect.width(), rect.height()]);
        metadata["pixels_per_point"] = serde_json::json!(ctx.pixels_per_point());
        metadata["native_pixels_per_point"] = serde_json::json!(ctx.native_pixels_per_point());
        metadata["zoom"] = serde_json::json!(ctx.zoom_factor());
        metadata["state"] = serde_json::json!(state);
        metadata["pointer_logical"] = serde_json::json!(pointer.map(|p| [p.x, p.y]));
        metadata["egui_pointer_logical"] = serde_json::json!(ctx.pointer_hover_pos().map(|p| [p.x, p.y]));
        if let Some(logo) = ctx.data(|data| data.get_temp::<serde_json::Value>(egui::Id::unique("op13::logo-qa"))) {
            metadata["logo"] = logo;
        }
        if let Some(controls) = ctx.data(|data| data.get_temp::<serde_json::Value>(egui::Id::unique("op13::appearance-controls"))) {
            metadata["appearance_controls"] = controls;
        }
        metadata["pointer_physical"] = serde_json::json!(pointer.map(|p| [p.x * ctx.pixels_per_point(), p.y * ctx.pixels_per_point()]));
        if let Some(light) = ctx.data(|data| data.get_temp::<PointerLight>(pointer_light_id())) {
            metadata["light_logical"] = serde_json::json!([light.center.x, light.center.y]);
            metadata["light_physical"] = serde_json::json!([light.center.x * ctx.pixels_per_point(), light.center.y * ctx.pixels_per_point()]);
            metadata["light_alpha"] = serde_json::json!(light.alpha);
        }
        if let Some(material) = ctx.data(|data| data.get_temp::<FrameMaterial>(frame_material_id())) {
            metadata["light_intensity_rendered"] = serde_json::json!(material.intensity);
            metadata["light_radius_rendered"] = serde_json::json!(material.radius);
        }
        if let Some(mapping) = ctx.data(|data| data.get_temp::<Rect>(egui::Id::unique("op13::backdrop-mapping"))) {
            metadata["backdrop_rect"] = serde_json::json!([mapping.min.x, mapping.min.y, mapping.max.x, mapping.max.y]);
        }
        if let Some(mapping) = ctx.data(|data| data.get_temp::<Rect>(egui::Id::unique("op13::preview-mapping"))) {
            metadata["preview_backdrop_rect"] = serde_json::json!([mapping.min.x, mapping.min.y, mapping.max.x, mapping.max.y]);
        }
        let pending = Arc::clone(&self.pending);
        pending.fetch_add(1, Ordering::Release);
        ctx.request_screenshot(move |framebuffer| {
            std::thread::spawn(move || {
                let result = (|| -> Result<(), Box<dyn std::error::Error>> {
                    let bytes: Vec<u8> = framebuffer.pixels.iter().flat_map(|pixel| pixel.to_array()).collect();
                    image::save_buffer_with_format(&image_path, &bytes, framebuffer.size[0] as u32, framebuffer.size[1] as u32, image::ColorType::Rgba8, image::ImageFormat::Png)?;
                    metadata["framebuffer_size"] = serde_json::json!(framebuffer.size);
                    std::fs::write(metadata_path, serde_json::to_vec_pretty(&metadata)?)?;
                    Ok(())
                })();
                if let Err(error) = result { eprintln!("UI framebuffer capture failed: {error}"); }
                pending.fetch_sub(1, Ordering::Release);
            });
        });
    }
}
