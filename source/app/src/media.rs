//! Local image/video wallpapers. Decoders never execute scene scripts or URLs.
//! Media Foundation is loaded from Windows' system directory only when needed,
//! so an edition without it can still run the builder and use image wallpapers.

use std::fs::OpenOptions;
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use eframe::egui::ColorImage;
use crate::mpkg::{Package, WallpaperKind};

const MAX_IMAGE_BYTES: u64 = 256 * 1024 * 1024;
const MAX_VIDEO_BYTES: u64 = 4 * 1024 * 1024 * 1024;
const MAX_VIDEO_DIMENSION: u32 = 8192;
const MAX_VIDEO_PIXELS: u64 = 34_000_000;
const MAX_FRAME_SIDE: u32 = 1920;
const PRESENT_INTERVAL: Duration = Duration::from_millis(33);

/// A package video lease owns one randomly named file and its empty directory.
/// Package member names are never used as destination paths.
#[derive(Debug)]
pub struct VideoLease { path: PathBuf, directory: PathBuf }
impl Drop for VideoLease {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.path);
        let _ = std::fs::remove_dir(&self.directory);
    }
}

pub enum WallpaperSource {
    Image { #[allow(dead_code)] path: PathBuf, image: ColorImage, label: String },
    Video { path: PathBuf, label: String, lease: Option<Arc<VideoLease>> },
}

fn image_reader<R: std::io::BufRead + std::io::Seek>(mut reader: image::ImageReader<R>) -> Result<ColorImage, String> {
    if !matches!(reader.format(), Some(image::ImageFormat::Png | image::ImageFormat::Jpeg)) {
        return Err("请选择 PNG 或 JPG 图片".into());
    }
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(MAX_IMAGE_BYTES);
    limits.max_image_width = Some(16_384);
    limits.max_image_height = Some(16_384);
    reader.limits(limits);
    let rgba = reader.decode().map_err(|e| format!("壁纸图片读取失败：{e}"))?.thumbnail(2048, 2048).to_rgba8();
    Ok(ColorImage::from_rgba_unmultiplied([rgba.width() as usize, rgba.height() as usize], rgba.as_raw()))
}

pub fn load_wallpaper(path: impl AsRef<Path>) -> Result<WallpaperSource, String> {
    let path = path.as_ref();
    let metadata = std::fs::metadata(path).map_err(|e| format!("壁纸无法打开：{e}"))?;
    if !metadata.is_file() { return Err("请选择本地壁纸文件".into()); }
    let extension = path.extension().and_then(|v| v.to_str()).unwrap_or("").to_ascii_lowercase();
    if extension == "mpkg" {
        let mut package = Package::open(path)?;
        let selected = package.select()?;
        return match selected.kind {
            WallpaperKind::Image => {
                let bytes = package.read(&selected.entry, MAX_IMAGE_BYTES)?;
                let reader = image::ImageReader::new(Cursor::new(bytes)).with_guessed_format().map_err(|e| e.to_string())?;
                Ok(WallpaperSource::Image { path: path.to_owned(), image: image_reader(reader)?, label: selected.label })
            }
            WallpaperKind::Video => {
                if selected.entry.size > MAX_VIDEO_BYTES { return Err("视频壁纸不能超过 4 GiB".into()); }
                let directory = std::env::temp_dir().join(format!("op13-wallpaper-{:016x}", rand::random::<u64>()));
                std::fs::create_dir(&directory).map_err(|e| format!("视频缓存目录创建失败：{e}"))?;
                let ext = Path::new(&selected.entry.name).extension().and_then(|s| s.to_str()).unwrap_or("mp4").to_ascii_lowercase();
                let extracted = directory.join(format!("wallpaper.{ext}"));
                let lease = Arc::new(VideoLease { path: extracted.clone(), directory });
                let mut output = OpenOptions::new().create_new(true).write(true).open(&extracted).map_err(|e| format!("视频缓存创建失败：{e}"))?;
                package.copy_to(&selected.entry, &mut output)?;
                drop(output);
                Ok(WallpaperSource::Video { path: extracted, label: selected.label, lease: Some(lease) })
            }
        };
    }
    match crate::mpkg::media_kind(path.to_string_lossy().as_ref()) {
        Some(WallpaperKind::Image) => {
            if metadata.len() > MAX_IMAGE_BYTES { return Err("图片壁纸不能超过 256 MiB".into()); }
            let reader = image::ImageReader::open(path).map_err(|e| e.to_string())?.with_guessed_format().map_err(|e| e.to_string())?;
            Ok(WallpaperSource::Image { path: path.to_owned(), image: image_reader(reader)?, label: path.file_name().unwrap_or_default().to_string_lossy().into_owned() })
        }
        Some(WallpaperKind::Video) => {
            if metadata.len() > MAX_VIDEO_BYTES { return Err("视频壁纸不能超过 4 GiB".into()); }
            Ok(WallpaperSource::Video { path: path.to_owned(), label: path.file_name().unwrap_or_default().to_string_lossy().into_owned(), lease: None })
        }
        None => Err("请选择 PNG、JPG、视频或 MPKG 壁纸".into()),
    }
}

#[derive(Clone, Debug, serde::Serialize)]
pub struct MediaStatus {
    pub path: PathBuf,
    pub width: u32,
    pub height: u32,
    pub frames: u64,
    pub loops: u64,
    pub paused: bool,
    pub error: Option<String>,
    pub kind: String,
}

struct Playback {
    status: MediaStatus,
    latest: Option<ColorImage>,
    stopped: bool,
}

struct Shared { playback: Mutex<Playback>, changed: Condvar }

impl Shared {
    fn error(&self, message: String) {
        if let Ok(mut guard) = self.playback.lock() { guard.status.error = Some(message); }
        self.changed.notify_all();
    }
    fn stopped(&self) -> bool { self.playback.lock().map(|g| g.stopped).unwrap_or(true) }
    /// Waits are interruptible by close/pause and reset the presentation clock
    /// after a pause so that resuming never races to catch up old timestamps.
    fn ready(&self) -> Option<bool> {
        let mut guard = self.playback.lock().ok()?;
        let mut was_paused = false;
        while guard.status.paused && !guard.stopped {
            was_paused = true;
            guard = self.changed.wait(guard).ok()?;
        }
        if guard.stopped { None } else { Some(was_paused) }
    }
    fn wait_for(&self, duration: Duration) -> bool {
        let Ok(guard) = self.playback.lock() else { return false };
        if guard.stopped || guard.status.paused { return false; }
        self.changed.wait_timeout(guard, duration).map(|(g, _)| !g.stopped && !g.status.paused).unwrap_or(false)
    }
}

pub struct VideoWallpaper {
    shared: Arc<Shared>,
    worker: Option<JoinHandle<()>>,
}

impl VideoWallpaper {
    /// Opens in an internal thread; the GUI can wait for its first frame on its
    /// own picker worker. All COM objects stay in the internal decoder thread.
    #[allow(dead_code)]
    pub fn open(path: impl AsRef<Path>) -> Result<Self, String> {
        let original = path.as_ref().to_owned();
        Self::from_source(original.clone(), load_wallpaper(&original)?)
    }
    pub fn from_source(original: PathBuf, source: WallpaperSource) -> Result<Self, String> {
        let WallpaperSource::Video { path, lease, .. } = source else { return Err("此壁纸不是视频".into()) };
        let kind = if lease.is_some() { "MPKG 视频" } else { "视频" }.to_owned();
        let shared = Arc::new(Shared { playback: Mutex::new(Playback {
            status: MediaStatus { path: original, width: 0, height: 0, frames: 0, loops: 0, paused: false, error: None, kind },
            latest: None, stopped: false,
        }), changed: Condvar::new() });
        let decoder_state = shared.clone();
        let worker = std::thread::Builder::new().name("hyperos-video-wallpaper".into()).spawn(move || {
            let _lease = lease;
            #[cfg(windows)]
            if let Err(error) = windows_decoder::play(&path, &decoder_state) { decoder_state.error(error); }
            #[cfg(not(windows))]
            { let _ = path; decoder_state.error("当前系统没有 Windows 视频解码器".into()); }
        }).map_err(|e| format!("视频线程启动失败：{e}"))?;
        Ok(Self { shared, worker: Some(worker) })
    }
    pub fn poll_latest(&mut self) -> Option<ColorImage> { self.shared.playback.lock().ok()?.latest.take() }
    pub fn status(&self) -> MediaStatus {
        self.shared.playback.lock().unwrap_or_else(|p| p.into_inner()).status.clone()
    }
    pub fn set_paused(&mut self, paused: bool) {
        if let Ok(mut guard) = self.shared.playback.lock() { guard.status.paused = paused; }
        self.shared.changed.notify_all();
    }
    pub fn close(&mut self) {
        if let Ok(mut guard) = self.shared.playback.lock() { guard.stopped = true; guard.latest = None; }
        self.shared.changed.notify_all();
        if let Some(worker) = self.worker.take() {
            // Never block the GUI on a third-party OS codec. The thread owns all
            // handles and its cache lease and releases them when ReadSample returns.
            if worker.is_finished() { let _ = worker.join(); }
        }
    }
}
impl Drop for VideoWallpaper { fn drop(&mut self) { self.close(); } }

#[cfg(windows)]
mod windows_decoder {
    use super::*;
    use std::ffi::c_void;
    use std::mem::ManuallyDrop;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::{GUID, HRESULT, Interface};
    use windows::Win32::Media::MediaFoundation::*;
    use windows::Win32::System::Com::{CoInitializeEx, CoUninitialize, COINIT_MULTITHREADED};
    use windows::Win32::System::Com::StructuredStorage::{PROPVARIANT, PROPVARIANT_0, PROPVARIANT_0_0, PROPVARIANT_0_0_0};
    use windows::Win32::System::Variant::VT_I8;
    use windows_sys::Win32::Foundation::{FreeLibrary, HMODULE};
    use windows_sys::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryExW, LOAD_LIBRARY_SEARCH_SYSTEM32};

    type Startup = unsafe extern "system" fn(u32, u32) -> HRESULT;
    type Shutdown = unsafe extern "system" fn() -> HRESULT;
    type CreateAttributes = unsafe extern "system" fn(*mut *mut c_void, u32) -> HRESULT;
    type CreateMediaType = unsafe extern "system" fn(*mut *mut c_void) -> HRESULT;
    type CreateReader = unsafe extern "system" fn(*const u16, *mut c_void, *mut *mut c_void) -> HRESULT;

    struct Api {
        libraries: Vec<HMODULE>, startup: Startup, shutdown: Shutdown,
        attributes: CreateAttributes, media_type: CreateMediaType, reader: CreateReader,
        started: bool,
    }
    impl Api {
        unsafe fn new() -> Result<Self, String> {
            let mut libraries = Vec::new();
            for name in ["mfplat.dll", "mfreadwrite.dll"] {
                let wide: Vec<u16> = name.encode_utf16().chain(Some(0)).collect();
                let library = LoadLibraryExW(wide.as_ptr(), std::ptr::null_mut(), LOAD_LIBRARY_SEARCH_SYSTEM32);
                if library.is_null() {
                    for loaded in libraries { FreeLibrary(loaded); }
                    return Err("Windows 视频解码组件不可用，请选择图片壁纸".into());
                }
                libraries.push(library);
            }
            let get = |library: HMODULE, name: &'static [u8]| -> Result<unsafe extern "system" fn() -> isize, String> {
                GetProcAddress(library, name.as_ptr()).ok_or_else(|| "Windows 视频解码接口不完整".into())
            };
            let result = (|| Ok(Self {
                startup: std::mem::transmute::<_, Startup>(get(libraries[0], b"MFStartup\0")?),
                shutdown: std::mem::transmute::<_, Shutdown>(get(libraries[0], b"MFShutdown\0")?),
                attributes: std::mem::transmute::<_, CreateAttributes>(get(libraries[0], b"MFCreateAttributes\0")?),
                media_type: std::mem::transmute::<_, CreateMediaType>(get(libraries[0], b"MFCreateMediaType\0")?),
                reader: std::mem::transmute::<_, CreateReader>(get(libraries[1], b"MFCreateSourceReaderFromURL\0")?),
                libraries: libraries.clone(), started: false,
            }))();
            if result.is_err() { for loaded in libraries { FreeLibrary(loaded); } }
            result
        }
        unsafe fn start(&mut self) -> Result<(), String> {
            (self.startup)(MF_VERSION, MFSTARTUP_FULL).ok().map_err(|e| format!("视频解码器初始化失败：{e}"))?;
            self.started = true;
            Ok(())
        }
        unsafe fn attributes(&self) -> windows::core::Result<IMFAttributes> {
            let mut pointer = std::ptr::null_mut();
            (self.attributes)(&mut pointer, 4).ok()?;
            Ok(IMFAttributes::from_raw(pointer))
        }
        unsafe fn media_type(&self) -> windows::core::Result<IMFMediaType> {
            let mut pointer = std::ptr::null_mut();
            (self.media_type)(&mut pointer).ok()?;
            Ok(IMFMediaType::from_raw(pointer))
        }
        unsafe fn reader(&self, path: &Path, attributes: &IMFAttributes) -> windows::core::Result<IMFSourceReader> {
            let wide: Vec<u16> = path.as_os_str().encode_wide().chain(Some(0)).collect();
            let mut pointer = std::ptr::null_mut();
            (self.reader)(wide.as_ptr(), attributes.as_raw(), &mut pointer).ok()?;
            Ok(IMFSourceReader::from_raw(pointer))
        }
    }
    impl Drop for Api {
        fn drop(&mut self) { unsafe {
            if self.started { let _ = (self.shutdown)(); }
            for library in self.libraries.drain(..).rev() { FreeLibrary(library); }
        } }
    }
    struct Com;
    impl Com {
        unsafe fn new() -> Result<Self, String> {
            CoInitializeEx(None, COINIT_MULTITHREADED).ok().map_err(|e| e.to_string())?;
            Ok(Self)
        }
    }
    impl Drop for Com { fn drop(&mut self) { unsafe { CoUninitialize(); } } }

    #[derive(Clone, Copy)]
    struct FrameLayout { width: u32, height: u32, stride: i32, left: u32, top: u32, visible_width: u32, visible_height: u32 }

    fn dimensions(media: &IMFMediaType) -> Result<FrameLayout, String> {
        let packed = unsafe { media.GetUINT64(&MF_MT_FRAME_SIZE) }.map_err(|e| e.to_string())?;
        let (width, height) = ((packed >> 32) as u32, packed as u32);
        if width == 0 || height == 0 || width > MAX_VIDEO_DIMENSION || height > MAX_VIDEO_DIMENSION
            || u64::from(width) * u64::from(height) > MAX_VIDEO_PIXELS {
            return Err("视频分辨率过大，支持最大 8192 像素边长且不超过 3400 万像素".into());
        }
        let stride = unsafe { media.GetUINT32(&MF_MT_DEFAULT_STRIDE) }.map(|s| s as i32).unwrap_or((width * 4) as i32);
        if stride.unsigned_abs() < width * 4 { return Err("视频解码器返回了无效行跨度".into()); }
        let mut layout = FrameLayout { width, height, stride, left: 0, top: 0, visible_width: width, visible_height: height };
        for key in [&MF_MT_MINIMUM_DISPLAY_APERTURE, &MF_MT_GEOMETRIC_APERTURE] {
            let mut bytes = [0u8; std::mem::size_of::<MFVideoArea>()];
            if unsafe { media.GetBlob(key, &mut bytes, None) }.is_err() { continue; }
            let area: MFVideoArea = unsafe { std::ptr::read_unaligned(bytes.as_ptr().cast()) };
            if area.OffsetX.value < 0 || area.OffsetY.value < 0 || area.Area.cx <= 0 || area.Area.cy <= 0 { continue; }
            let (left, top, visible_width, visible_height) = (area.OffsetX.value as u32, area.OffsetY.value as u32, area.Area.cx as u32, area.Area.cy as u32);
            if left.saturating_add(visible_width) <= width && top.saturating_add(visible_height) <= height {
                layout.left = left; layout.top = top;
                layout.visible_width = visible_width; layout.visible_height = visible_height;
                break;
            }
        }
        Ok(layout)
    }

    struct LockedBuffer { buffer: IMFMediaBuffer }
    impl Drop for LockedBuffer { fn drop(&mut self) { unsafe { let _ = self.buffer.Unlock(); } } }

    fn frame(sample: &IMFSample, layout: FrameLayout) -> Result<ColorImage, String> {
        let FrameLayout { width, height, stride, left, top, visible_width, visible_height } = layout;
        let buffer = unsafe { sample.ConvertToContiguousBuffer() }.map_err(|e| e.to_string())?;
        let mut pointer = std::ptr::null_mut();
        let mut length = 0u32;
        unsafe { buffer.Lock(&mut pointer, None, Some(&mut length)) }.map_err(|e| e.to_string())?;
        let _lock = LockedBuffer { buffer };
        let row = u64::from(stride.unsigned_abs());
        let needed = row.checked_mul(u64::from(height - 1)).and_then(|n| n.checked_add(u64::from(width) * 4)).ok_or("视频帧长度溢出")?;
        if pointer.is_null() || needed > u64::from(length) { return Err("视频解码器返回了截断的 RGB 帧".into()); }
        let scale = (MAX_FRAME_SIDE as f32 / visible_width.max(visible_height) as f32).min(1.0);
        let output_width = ((visible_width as f32 * scale).round() as u32).max(1);
        let output_height = ((visible_height as f32 * scale).round() as u32).max(1);
        let input = unsafe { std::slice::from_raw_parts(pointer, length as usize) };
        let mut rgba = Vec::with_capacity(output_width as usize * output_height as usize * 4);
        for y in 0..output_height {
            let source_y = top as u64 + y as u64 * visible_height as u64 / output_height as u64;
            let actual_y = if stride < 0 { u64::from(height - 1) - source_y } else { source_y };
            let start = (actual_y * row) as usize;
            for x in 0..output_width {
                let source_x = left as u64 + x as u64 * visible_width as u64 / output_width as u64;
                let p = start + source_x as usize * 4;
                rgba.extend_from_slice(&[input[p + 2], input[p + 1], input[p], 255]);
            }
        }
        Ok(ColorImage::from_rgba_unmultiplied([output_width as usize, output_height as usize], &rgba))
    }

    unsafe fn seek_start(reader: &IMFSourceReader) -> windows::core::Result<()> {
        let zero = PROPVARIANT { Anonymous: PROPVARIANT_0 {
            Anonymous: ManuallyDrop::new(PROPVARIANT_0_0 { vt: VT_I8,
                wReserved1: 0, wReserved2: 0, wReserved3: 0,
                Anonymous: PROPVARIANT_0_0_0 { hVal: 0 },
            }),
        } };
        reader.SetCurrentPosition(&GUID::zeroed(), &zero)
    }

    pub fn play(path: &Path, shared: &Shared) -> Result<(), String> { unsafe {
        let _com = Com::new()?;
        let mut api = Api::new()?;
        api.start()?;
        let attributes = api.attributes().map_err(|e| e.to_string())?;
        attributes.SetUINT32(&MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING, 1).map_err(|e| e.to_string())?;
        // System source reader selects installed transforms; no network codecs,
        // audio stream, executable plugins or Wallpaper Engine runtime are loaded.
        let _ = attributes.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 1);
        let canonical = path.canonicalize().map_err(|e| format!("视频路径无法读取：{e}"))?;
        let canonical_text = canonical.to_string_lossy();
        let usable = if let Some(unc) = canonical_text.strip_prefix("\\\\?\\UNC\\") {
            PathBuf::from(format!("\\\\{unc}"))
        } else if let Some(plain) = canonical_text.strip_prefix("\\\\?\\") { PathBuf::from(plain) } else { canonical };
        let reader = api.reader(&usable, &attributes).map_err(|e| format!("视频无法解码，请换用系统支持的 MP4 / H.264 视频：{e}"))?;
        let stream = MF_SOURCE_READER_FIRST_VIDEO_STREAM.0 as u32;
        reader.SetStreamSelection(MF_SOURCE_READER_ALL_STREAMS.0 as u32, false).map_err(|e| e.to_string())?;
        reader.SetStreamSelection(stream, true).map_err(|e| e.to_string())?;
        let output = api.media_type().map_err(|e| e.to_string())?;
        output.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video).map_err(|e| e.to_string())?;
        output.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_RGB32).map_err(|e| e.to_string())?;
        reader.SetCurrentMediaType(stream, None, &output).map_err(|e| format!("系统没有此视频格式的解码器：{e}"))?;
        let mut layout = dimensions(&reader.GetCurrentMediaType(stream).map_err(|e| e.to_string())?)?;
        if let Ok(mut guard) = shared.playback.lock() { guard.status.width = layout.visible_width; guard.status.height = layout.visible_height; }
        let mut clock: Option<(Instant, i64)> = None;
        let mut last_present: Option<Instant> = None;
        let mut loop_frames = 0u64;
        while !shared.stopped() {
            let Some(resumed) = shared.ready() else { break };
            if resumed { clock = None; last_present = None; }
            let mut flags = 0u32;
            let mut timestamp = 0i64;
            let mut sample = None;
            reader.ReadSample(stream, 0, None, Some(&mut flags), Some(&mut timestamp), Some(&mut sample)).map_err(|e| format!("视频读取失败：{e}"))?;
            if flags & MF_SOURCE_READERF_ERROR.0 as u32 != 0 { return Err("系统视频解码器报告错误".into()); }
            if flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED.0 as u32 != 0 {
                layout = dimensions(&reader.GetCurrentMediaType(stream).map_err(|e| e.to_string())?)?;
                if let Ok(mut guard) = shared.playback.lock() { guard.status.width = layout.visible_width; guard.status.height = layout.visible_height; }
            }
            if flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32 != 0 {
                if loop_frames == 0 { return Err("视频文件没有可播放的画面".into()); }
                seek_start(&reader).map_err(|e| format!("视频循环失败：{e}"))?;
                if let Ok(mut guard) = shared.playback.lock() { guard.status.loops += 1; }
                clock = None; last_present = None; loop_frames = 0;
                continue;
            }
            let Some(sample) = sample else { shared.wait_for(Duration::from_millis(2)); continue };
            loop_frames += 1;
            let (origin, first_timestamp) = *clock.get_or_insert((Instant::now(), timestamp));
            let ticks = timestamp.saturating_sub(first_timestamp).max(0) as u64;
            let scheduled = Duration::from_nanos(ticks.saturating_mul(100));
            while scheduled > origin.elapsed() && !shared.stopped() {
                let remaining = scheduled.saturating_sub(origin.elapsed());
                if !shared.wait_for(remaining.min(Duration::from_millis(20))) { break; }
            }
            if shared.stopped() { break; }
            let mut guard = shared.playback.lock().map_err(|e| e.to_string())?;
            if guard.status.paused { continue; }
            drop(guard);
            let now = Instant::now();
            if last_present.is_some_and(|previous| now.duration_since(previous) < PRESENT_INTERVAL) { continue; }
            let image = frame(&sample, layout)?;
            guard = shared.playback.lock().map_err(|e| e.to_string())?;
            if !guard.stopped && !guard.status.paused {
                guard.latest = Some(image);
                guard.status.frames += 1;
                last_present = Some(now);
            }
        }
        // reader/attributes/output drop before Api's MFShutdown and DLL release.
        Ok(())
    } }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn package_lease_cleans_only_its_file() {
        let directory = std::env::temp_dir().join(format!("op13-wallpaper-test-{:016x}", rand::random::<u64>()));
        std::fs::create_dir(&directory).unwrap();
        let owned = directory.join("wallpaper.mp4");
        let foreign = directory.join("keep.txt");
        std::fs::write(&owned, b"test").unwrap();
        std::fs::write(&foreign, b"keep").unwrap();
        drop(VideoLease { path: owned.clone(), directory: directory.clone() });
        assert!(!owned.exists());
        assert_eq!(std::fs::read(&foreign).unwrap(), b"keep");
        std::fs::remove_file(foreign).unwrap();
        std::fs::remove_dir(directory).unwrap();
    }
    /// Set OP13_MEDIA_TEST_FILE to a real local fixture for the decoder check.
    /// This cannot claim codec verification if no fixture was supplied.
    #[test]
    #[cfg(windows)]
    fn windows_video_changes_loops_pauses_and_reopens() {
        let Some(path) = std::env::var_os("OP13_MEDIA_TEST_FILE") else { return };
        let path = PathBuf::from(path);
        let mut wallpaper = VideoWallpaper::open(&path).unwrap();
        let deadline = Instant::now() + Duration::from_secs(20);
        let mut first = None;
        let mut changed = false;
        while Instant::now() < deadline {
            let status = wallpaper.status();
            assert!(status.error.is_none(), "{:?}", status.error);
            if let Some(image) = wallpaper.poll_latest() {
                if let Some(pixels) = &first { changed |= pixels != &image.pixels; } else { first = Some(image.pixels); }
            }
            if changed && status.loops >= 1 { break; }
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(changed, "No changing decoded frames");
        assert!(wallpaper.status().loops >= 1, "Loop not observed");
        wallpaper.set_paused(true);
        std::thread::sleep(Duration::from_millis(200));
        let paused = wallpaper.status().frames;
        std::thread::sleep(Duration::from_millis(400));
        assert_eq!(wallpaper.status().frames, paused);
        wallpaper.set_paused(false);
        let deadline = Instant::now() + Duration::from_secs(5);
        while wallpaper.status().frames == paused && Instant::now() < deadline { std::thread::sleep(Duration::from_millis(20)); }
        assert!(wallpaper.status().frames > paused);
        wallpaper.close();
        let mut reopened = VideoWallpaper::open(path).unwrap();
        let deadline = Instant::now() + Duration::from_secs(5);
        while reopened.status().frames == 0 && Instant::now() < deadline { std::thread::sleep(Duration::from_millis(20)); }
        assert!(reopened.status().frames > 0, "Reopen did not decode");
        reopened.close();
    }
}
