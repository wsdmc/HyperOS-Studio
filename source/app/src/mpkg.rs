//! Bounded, read-only Wallpaper Engine mobile package reader.
//!
//! Independently implemented from the documented layout and nine official
//! Android samples (PKGM0012/14/18). The directory's index is a payload-relative
//! byte offset, not an ordinal. Container parsing never extracts member paths.

use std::collections::HashSet;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

const MAX_PACKAGE: u64 = 4 * 1024 * 1024 * 1024;
const MAX_ENTRIES: u32 = 16_384;
const MAX_DIRECTORY: u64 = 16 * 1024 * 1024;
const MAX_JSON: u64 = 2 * 1024 * 1024;
const MAX_NAME: u32 = 4096;

#[derive(Debug, Clone)]
pub struct Entry {
    pub name: String,
    pub offset: u64,
    pub size: u64,
}

#[derive(Debug)]
pub struct Package {
    #[allow(dead_code)]
    pub path: PathBuf,
    #[allow(dead_code)]
    pub version: String,
    pub entries: Vec<Entry>,
    file: File,
    payload: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WallpaperKind {
    Image,
    Video,
}

#[derive(Debug, Clone)]
pub struct Selection {
    pub entry: Entry,
    pub kind: WallpaperKind,
    pub label: String,
}

fn read_u32(input: &mut impl Read) -> Result<u32, String> {
    let mut bytes = [0u8; 4];
    input.read_exact(&mut bytes).map_err(|_| "MPKG 文件头或目录被截断".to_owned())?;
    Ok(u32::from_le_bytes(bytes))
}

fn checked_name(name: &str) -> Result<String, String> {
    let normalized = name.replace('\\', "/");
    if normalized.is_empty() || normalized.starts_with('/') || normalized.contains(':')
        || normalized.chars().any(|c| c.is_control())
        || normalized.split('/').any(|part| part.is_empty() || part == "." || part == ".." || part.ends_with('.') || part.ends_with(' '))
    {
        return Err("MPKG 包含不安全的资源路径".into());
    }
    Ok(normalized)
}

impl Package {
    pub fn open(path: &Path) -> Result<Self, String> {
        let mut file = File::open(path).map_err(|e| format!("壁纸包无法打开：{e}"))?;
        let metadata = file.metadata().map_err(|e| e.to_string())?;
        let length = metadata.len();
        if !metadata.is_file() || !(16..=MAX_PACKAGE).contains(&length) {
            return Err("请选择不超过 4 GiB 的 MPKG 文件".into());
        }
        if read_u32(&mut file)? != 8 { return Err("不是受支持的 Wallpaper Engine MPKG 文件头".into()); }
        let mut magic = [0u8; 8];
        file.read_exact(&mut magic).map_err(|_| "MPKG 文件头被截断".to_owned())?;
        // Version 20 occurs in the shipped Android DEX; its layout is accepted
        // only if every structural and offset check below also passes.
        if !matches!(&magic, b"PKGM0012" | b"PKGM0014" | b"PKGM0018" | b"PKGM0020") {
            return Err(format!("暂不支持此 MPKG 版本（{}）", String::from_utf8_lossy(&magic)));
        }
        let version = String::from_utf8_lossy(&magic).into_owned();
        let count = read_u32(&mut file)?;
        if count == 0 || count > MAX_ENTRIES { return Err("MPKG 资源数量超出支持范围".into()); }
        let mut entries = Vec::with_capacity(count as usize);
        let mut names = HashSet::new();
        for _ in 0..count {
            let name_length = read_u32(&mut file)?;
            if name_length == 0 || name_length > MAX_NAME { return Err("MPKG 资源名称过长或为空".into()); }
            let mut name_bytes = vec![0u8; name_length as usize];
            file.read_exact(&mut name_bytes).map_err(|_| "MPKG 资源目录被截断".to_owned())?;
            let name = checked_name(std::str::from_utf8(&name_bytes).map_err(|_| "MPKG 资源名称不是 UTF-8".to_owned())?)?;
            if !names.insert(name.to_lowercase()) { return Err("MPKG 包含重复的资源名称".into()); }
            let offset = read_u32(&mut file)? as u64;
            let size = read_u32(&mut file)? as u64;
            entries.push(Entry { name, offset, size });
            if file.stream_position().map_err(|e| e.to_string())? > MAX_DIRECTORY { return Err("MPKG 目录超过 16 MiB".into()); }
        }
        let payload = file.stream_position().map_err(|e| e.to_string())?;
        let payload_size = length.checked_sub(payload).ok_or("MPKG 目录超出文件边界")?;
        let mut ranges: Vec<(u64, u64)> = entries.iter().map(|entry| {
            let end = entry.offset.checked_add(entry.size).ok_or("MPKG 资源范围溢出")?;
            if end > payload_size { return Err("MPKG 资源范围超出文件边界"); }
            Ok((entry.offset, end))
        }).collect::<Result<_, &str>>()?;
        ranges.sort_unstable();
        let mut end = 0;
        for (start, next) in ranges {
            if start != end { return Err("MPKG 资源范围重叠、存在空洞或格式未知".into()); }
            end = next;
        }
        if end != payload_size { return Err("MPKG 存在未识别的尾部数据".into()); }
        Ok(Self { path: path.to_owned(), version, entries, file, payload })
    }

    pub fn read(&mut self, entry: &Entry, limit: u64) -> Result<Vec<u8>, String> {
        if entry.size > limit { return Err("壁纸资源超过内存读取上限".into()); }
        self.file.seek(SeekFrom::Start(self.payload + entry.offset)).map_err(|e| e.to_string())?;
        let mut bytes = vec![0; entry.size as usize];
        self.file.read_exact(&mut bytes).map_err(|e| format!("MPKG 资源读取失败：{e}"))?;
        Ok(bytes)
    }

    pub fn copy_to(&mut self, entry: &Entry, output: &mut File) -> Result<(), String> {
        self.file.seek(SeekFrom::Start(self.payload + entry.offset)).map_err(|e| e.to_string())?;
        let copied = std::io::copy(&mut (&mut self.file).take(entry.size), output).map_err(|e| format!("壁纸视频缓存失败：{e}"))?;
        if copied != entry.size { return Err("MPKG 视频资源被截断".into()); }
        Ok(())
    }

    pub fn select(&mut self) -> Result<Selection, String> {
        let project_entry = self.entries.iter().find(|entry| entry.name.eq_ignore_ascii_case("project.json")).cloned();
        let project: serde_json::Value = if let Some(entry) = project_entry {
            let bytes = self.read(&entry, MAX_JSON)?;
            serde_json::from_slice(&bytes).map_err(|e| format!("MPKG project.json 无效：{e}"))?
        } else { serde_json::Value::Null };
        let title = project.get("title").and_then(|v| v.as_str()).unwrap_or("Wallpaper Engine");
        let label: String = title.chars().take(160).collect();
        let kind = project.get("type").and_then(|v| v.as_str()).map(|s| s.to_ascii_lowercase());
        if matches!(kind.as_deref(), Some("scene" | "web" | "application")) {
            return Err("此 MPKG 是场景或交互壁纸，需要 Wallpaper Engine 渲染器；请选择视频或图片壁纸包".into());
        }
        let declared = project.get("file").and_then(|v| v.as_str()).map(checked_name).transpose()?;
        if let Some(name) = declared {
            let entry = self.entries.iter().find(|entry| entry.name.eq_ignore_ascii_case(&name)).cloned()
                .ok_or("MPKG 声明的壁纸资源不存在")?;
            if entry.name.to_ascii_lowercase().ends_with(".json") {
                let scene: serde_json::Value = serde_json::from_slice(&self.read(&entry, MAX_JSON)?).map_err(|_| "壁纸场景 JSON 无效")?;
                if scene.get("objects").is_some() || scene.get("camera").is_some() {
                    return Err("此 MPKG 是旧版场景壁纸，需要 Wallpaper Engine 渲染器；预览图不能替代原动画".into());
                }
            }
            let media_kind = media_kind(&entry.name).ok_or("此 MPKG 的壁纸资源格式暂不支持")?;
            if let Some(declared_kind) = kind.as_deref() {
                if (declared_kind == "video" && media_kind != WallpaperKind::Video)
                    || (declared_kind == "image" && media_kind != WallpaperKind::Image)
                    || !matches!(declared_kind, "video" | "image")
                { return Err("MPKG 壁纸类型与资源格式不一致或未受支持".into()); }
            }
            return Ok(Selection { entry, kind: media_kind, label });
        }
        // Packages lacking project metadata are allowed only with one playable
        // non-preview asset and no scene/shader/script resources.
        if self.entries.iter().any(|entry| {
            let n = entry.name.to_ascii_lowercase();
            n.ends_with(".tex") || n.ends_with(".frag") || n.ends_with(".vert") || n.ends_with(".js") || n.ends_with(".json")
        }) { return Err("此 MPKG 未声明可播放的视频或图片，暂不支持其场景资源".into()); }
        let candidates: Vec<_> = self.entries.iter().filter(|entry| !entry.name.to_ascii_lowercase().contains("preview"))
            .filter_map(|entry| media_kind(&entry.name).map(|kind| (entry.clone(), kind))).collect();
        if candidates.len() != 1 { return Err("MPKG 没有唯一可播放的视频或图片资源".into()); }
        let (entry, kind) = candidates.into_iter().next().unwrap();
        Ok(Selection { entry, kind, label })
    }
}

pub fn media_kind(name: &str) -> Option<WallpaperKind> {
    let extension = Path::new(name).extension()?.to_str()?.to_ascii_lowercase();
    match extension.as_str() {
        "png" | "jpg" | "jpeg" => Some(WallpaperKind::Image),
        "mp4" | "m4v" | "mov" | "wmv" | "avi" | "mkv" | "webm" => Some(WallpaperKind::Video),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(entries: &[(&str, &[u8])], offsets: Option<&[u32]>) -> PathBuf {
        let path = std::env::temp_dir().join(format!("op13-mpkg-test-{:016x}.mpkg", rand::random::<u64>()));
        let mut bytes = 8u32.to_le_bytes().to_vec();
        bytes.extend_from_slice(b"PKGM0018");
        bytes.extend_from_slice(&(entries.len() as u32).to_le_bytes());
        let mut offset = 0u32;
        for (index, (name, data)) in entries.iter().enumerate() {
            bytes.extend_from_slice(&(name.len() as u32).to_le_bytes());
            bytes.extend_from_slice(name.as_bytes());
            bytes.extend_from_slice(&offsets.map(|v| v[index]).unwrap_or(offset).to_le_bytes());
            bytes.extend_from_slice(&(data.len() as u32).to_le_bytes());
            offset += data.len() as u32;
        }
        for (_, data) in entries { bytes.extend_from_slice(data); }
        std::fs::write(&path, bytes).unwrap();
        path
    }
    #[test]
    fn rejects_untrusted_paths_duplicates_offsets_and_truncation() {
        for path in [fixture(&[("../evil.mp4", b"x")], None),
            fixture(&[("x.mp4", b"a"), ("X.mp4", b"b")], None),
            fixture(&[("x.mp4", b"aaaa"), ("y.mp4", b"bbbb")], Some(&[0, 1])),
            fixture(&[("C:/evil.mp4", b"x")], None)] {
            assert!(Package::open(&path).is_err());
            std::fs::remove_file(path).unwrap();
        }
        let path = fixture(&[("x.mp4", b"aaaa")], None);
        let file = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
        file.set_len(file.metadata().unwrap().len() - 1).unwrap();
        drop(file);
        assert!(Package::open(&path).is_err());
        std::fs::remove_file(path).unwrap();
    }
    #[test]
    fn selects_declared_asset_never_scene_preview() {
        let path = fixture(&[("project.json", br#"{"type":"video","file":"wallpaper.mp4","title":"Fixture"}"#),
            ("preview.jpg", b"preview"), ("wallpaper.mp4", b"video")], None);
        let mut package = Package::open(&path).unwrap();
        let selected = package.select().unwrap();
        assert_eq!(selected.kind, WallpaperKind::Video);
        assert_eq!(package.read(&selected.entry, 32).unwrap(), b"video");
        std::fs::remove_file(path).unwrap();
        let path = fixture(&[("project.json", br#"{"type":"scene","file":"scene.json"}"#),
            ("preview.jpg", b"preview"), ("scene.json", b"{}")], None);
        assert!(Package::open(&path).unwrap().select().unwrap_err().contains("场景"));
        std::fs::remove_file(path).unwrap();
    }
    #[test]
    fn official_samples_use_payload_offsets_and_are_scenes() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../references/unmpkg/.samples");
        if !root.is_dir() { return; }
        let mut count = 0;
        for path in std::fs::read_dir(root).unwrap() {
            let path = path.unwrap().path();
            if path.extension().and_then(|s| s.to_str()) != Some("mpkg") { continue; }
            let mut package = Package::open(&path).unwrap();
            let error = package.select().unwrap_err();
            assert!(error.contains("场景"), "{}: {error}", path.display());
            count += 1;
        }
        assert_eq!(count, 9);
    }
}
