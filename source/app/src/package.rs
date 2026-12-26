use anyhow::{bail, Context, Result};
use flate2::{read::GzDecoder, write::GzEncoder, Compression};
use fs2::FileExt;
use serde::{Deserialize, Serialize};
use std::{
    collections::HashSet,
    fs::{self, File, OpenOptions},
    io::{self, BufWriter, Read, Seek, SeekFrom, Write},
    path::{Component, Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, UNIX_EPOCH},
};

const MAGIC: &[u8; 16] = b"OP13RUSTPKG0001\0";
const FOOTER: u64 = 40;
const MAX_EXE: u64 = 4 * 1024 * 1024 * 1024 - 1;
const BUNDLE_ARCHIVE: &str = "runtime-bundle.tar.gz";
const BUNDLE_THRESHOLD: usize = 32;

#[derive(Clone, Debug, Serialize, Deserialize)]
struct Entry {
    path: String,
    offset: u64,
    bytes: u64,
}

#[derive(Debug, Serialize, Deserialize)]
struct Index {
    schema: u32,
    host_bytes: u64,
    build_id: String,
    files: Vec<Entry>,
}

fn index(path: &Path) -> Result<Option<Index>> {
    let mut file = File::open(path)?;
    let length = file.metadata()?.len();
    if length < FOOTER {
        return Ok(None);
    }
    file.seek(SeekFrom::End(-16))?;
    let mut magic = [0; 16];
    file.read_exact(&mut magic)?;
    if &magic != MAGIC {
        return Ok(None);
    }
    file.seek(SeekFrom::End(-(FOOTER as i64)))?;
    let mut number = [0; 8];
    file.read_exact(&mut number)?;
    let offset = u64::from_le_bytes(number);
    file.read_exact(&mut number)?;
    let bytes = u64::from_le_bytes(number);
    file.read_exact(&mut number)?;
    let host_bytes = u64::from_le_bytes(number);
    if bytes > 16 * 1024 * 1024 || offset.checked_add(bytes) != Some(length - FOOTER) || offset < host_bytes {
        bail!("内置资源索引不完整");
    }
    file.seek(SeekFrom::Start(offset))?;
    let mut body = vec![0; bytes as usize];
    file.read_exact(&mut body)?;
    let result: Index = serde_json::from_slice(&body).context("读取内置资源索引")?;
    if result.schema != 1 || result.host_bytes != host_bytes || result.files.is_empty() {
        bail!("内置资源索引版本无效");
    }
    let mut previous = host_bytes;
    let mut seen = HashSet::new();
    for entry in &result.files {
        safe_relative(&entry.path)?;
        if !seen.insert(entry.path.to_lowercase())
            || entry.offset != previous
            || entry.offset.checked_add(entry.bytes).is_none_or(|v| v > offset)
        {
            bail!("内置资源布局无效");
        }
        previous = entry.offset + entry.bytes;
    }
    if previous != offset {
        bail!("内置资源长度不一致");
    }
    Ok(Some(result))
}

pub(crate) fn redirected(path: &Path) -> Result<bool> {
    let metadata = match fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error.into()),
    };
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if metadata.file_attributes() & 0x400 != 0 {
            return Ok(true);
        }
    }
    Ok(metadata.file_type().is_symlink())
}

pub(crate) fn strip_verbatim_path(path: &Path) -> PathBuf {
    #[cfg(windows)]
    {
        let s = path.to_string_lossy();
        if let Some(unc) = s.strip_prefix(r"\\?\UNC\") {
            return PathBuf::from(format!(r"\\{unc}"));
        }
        if let Some(rest) = s.strip_prefix(r"\\?\") {
            return PathBuf::from(rest);
        }
    }
    path.to_path_buf()
}

pub(crate) fn plain_path(path: &Path) -> Result<PathBuf> {
    let absolute = strip_verbatim_path(&std::path::absolute(path)?);
    if absolute.components().any(|part| matches!(part, Component::ParentDir)) {
        bail!("路径不能含父目录跳转: {}", path.display());
    }
    let mut current = PathBuf::new();
    for part in absolute.components() {
        current.push(part);
        // A verbatim drive prefix (\\?\E:) is not a filesystem object until
        // its root separator has been appended.
        if matches!(part, Component::Prefix(_)) {
            continue;
        }
        if redirected(&current)? {
            bail!("工作路径不能是符号链接或目录联接: {}", current.display());
        }
    }
    Ok(absolute)
}

#[cfg(windows)]
fn windows_path_key(path: &Path) -> String {
    let normalized = path.to_string_lossy().replace('/', "\\").trim_end_matches('\\').to_lowercase();
    if let Some(unc) = normalized.strip_prefix("\\\\?\\unc\\") {
        format!("\\\\{unc}")
    } else {
        normalized.strip_prefix("\\\\?\\").unwrap_or(&normalized).to_string()
    }
}

pub(crate) fn paths_separate(first: &Path, second: &Path) -> bool {
    #[cfg(windows)]
    {
        let first = windows_path_key(first);
        let second = windows_path_key(second);
        !(first == second || first.starts_with(&(second.clone() + "\\")) || second.starts_with(&(first + "\\")))
    }
    #[cfg(not(windows))]
    {
        !(first.starts_with(second) || second.starts_with(first))
    }
}

#[cfg(windows)]
pub(crate) fn wide_verbatim_path(path: &Path) -> Vec<u16> {
    use std::os::windows::ffi::OsStrExt;
    if !path.is_absolute() {
        return path.as_os_str().encode_wide().chain(std::iter::once(0)).collect();
    }
    let normalized = path.to_string_lossy().replace('/', "\\");
    let prefixed = if normalized.starts_with(r"\\?\") {
        normalized
    } else if let Some(unc) = normalized.strip_prefix(r"\\") {
        format!(r"\\?\UNC\{unc}")
    } else {
        format!(r"\\?\{normalized}")
    };
    std::ffi::OsStr::new(&prefixed).encode_wide().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
pub(crate) fn clear_win_readonly_system(path: &Path) {
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileAttributesW, SetFileAttributesW, FILE_ATTRIBUTE_NORMAL, FILE_ATTRIBUTE_READONLY,
        FILE_ATTRIBUTE_SYSTEM, INVALID_FILE_ATTRIBUTES,
    };
    let wide = wide_verbatim_path(path);
    unsafe {
        let attrs = GetFileAttributesW(wide.as_ptr());
        if attrs != INVALID_FILE_ATTRIBUTES && (attrs & (FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_SYSTEM)) != 0 {
            let cleared = attrs & !(FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_SYSTEM);
            let _ = SetFileAttributesW(wide.as_ptr(), if cleared == 0 { FILE_ATTRIBUTE_NORMAL } else { cleared });
        }
    }
}

#[cfg(not(windows))]
pub(crate) fn clear_win_readonly_system(_path: &Path) {}

#[cfg(windows)]
fn set_win_system_attribute(path: &Path) {
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileAttributesW, SetFileAttributesW, FILE_ATTRIBUTE_SYSTEM, INVALID_FILE_ATTRIBUTES,
    };
    let wide = wide_verbatim_path(path);
    unsafe {
        let attrs = GetFileAttributesW(wide.as_ptr());
        let next = if attrs == INVALID_FILE_ATTRIBUTES { FILE_ATTRIBUTE_SYSTEM } else { attrs | FILE_ATTRIBUTE_SYSTEM };
        let _ = SetFileAttributesW(wide.as_ptr(), next);
    }
}

#[cfg(not(windows))]
fn set_win_system_attribute(_path: &Path) {}

fn safe_relative(name: &str) -> Result<()> {
    if name.is_empty()
        || name.contains('\\')
        || name.contains(':')
        || name.contains('\0')
        || name.starts_with('/')
        || name
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == ".." || part.ends_with('.') || part.ends_with(' '))
    {
        bail!("资源路径越界: {name}");
    }
    Ok(())
}

fn resolve_safe_tar_symlink(entry_rel: &str, link_target: &str) -> Result<String> {
    if link_target.is_empty() || link_target.contains('\\') || link_target.contains(':') || link_target.contains('\0') || link_target.starts_with('/') {
        bail!("资源符号链接越界: {entry_rel} -> {link_target}");
    }
    let mut stack: Vec<&str> = entry_rel.split('/').collect();
    stack.pop(); // parent directory of entry_rel inside root
    for part in link_target.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            if stack.pop().is_none() {
                bail!("资源符号链接逃逸出运行环境根目录: {entry_rel} -> {link_target}");
            }
        } else if part.ends_with('.') || part.ends_with(' ') {
            bail!("资源符号链接包含非法段: {entry_rel} -> {link_target}");
        } else {
            stack.push(part);
        }
    }
    if stack.is_empty() {
        bail!("资源符号链接目标无效: {entry_rel} -> {link_target}");
    }
    Ok(link_target.to_string())
}

enum SourceNode {
    Dir(PathBuf),
    File(PathBuf),
}

fn collect_source_nodes(root: &Path, relative: &Path, dirs_and_files: &mut Vec<SourceNode>, files_only: &mut Vec<PathBuf>) -> Result<()> {
    let mut items = fs::read_dir(root.join(relative))?.collect::<io::Result<Vec<_>>>()?;
    items.sort_by_key(|entry| entry.file_name());
    for entry in items {
        let file_name = entry.file_name();
        if relative.as_os_str().is_empty() && matches!(file_name.to_str(), Some(".op13-runtime.json" | ".extract.lock")) {
            continue;
        }
        let name = relative.join(file_name);
        let path = root.join(&name);
        if redirected(&path)? {
            bail!("封包资源不能含链接: {}", path.display());
        }
        let kind = entry.file_type()?;
        if kind.is_dir() {
            dirs_and_files.push(SourceNode::Dir(name.clone()));
            collect_source_nodes(root, &name, dirs_and_files, files_only)?;
        } else if kind.is_file() {
            dirs_and_files.push(SourceNode::File(name.clone()));
            files_only.push(name);
        } else {
            bail!("不支持的资源文件: {}", path.display());
        }
    }
    Ok(())
}

struct BoundedWriter<'a, W> {
    inner: &'a mut W,
    position: u64,
    limit: u64,
}

impl<W: Write> Write for BoundedWriter<'_, W> {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let next = self
            .position
            .checked_add(buf.len() as u64)
            .ok_or_else(|| io::Error::other("封包偏移溢出"))?;
        if next > self.limit {
            return Err(io::Error::other("候选 EXE 将超过 Windows 4 GiB 加载边界；需要继续精简运行环境"));
        }
        let written = self.inner.write(buf)?;
        self.position += written as u64;
        Ok(written)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

pub fn build(source: &Path, output: &Path) -> Result<()> {
    let exe = std::env::current_exe()?;
    build_from_host(&exe, source, output)
}

fn build_from_host(host_exe: &Path, source: &Path, output: &Path) -> Result<()> {
    let source = strip_verbatim_path(&plain_path(source)?.canonicalize()?);
    let output = plain_path(output)?;
    if !paths_separate(&output, &source) {
        bail!("EXE 输出必须与运行环境来源分开");
    }
    if !paths_separate(&output, host_exe) {
        bail!("不能覆盖正在执行的 EXE");
    }
    let manifest_path = source.join("manifest.json");
    let manifest: serde_json::Value = serde_json::from_reader(File::open(&manifest_path)?)?;
    let build_id = manifest["build_id"].as_str().context("运行环境清单必须含 build_id")?.to_string();
    if !build_id.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_' || c == b'.')
        || build_id.len() > 96
        || build_id.is_empty()
    {
        bail!("运行环境 build_id 无效");
    }
    let host_bytes = index(host_exe)?.map_or(fs::metadata(host_exe)?.len(), |v| v.host_bytes);
    let mut nodes = Vec::new();
    let mut selected = Vec::new();
    collect_source_nodes(&source, Path::new(""), &mut nodes, &mut selected)?;

    let already_bundled = selected.len() == 2
        && selected.iter().any(|p| p == Path::new("manifest.json"))
        && selected.iter().any(|p| p == Path::new(BUNDLE_ARCHIVE));
    let should_bundle = !already_bundled && selected.len() > BUNDLE_THRESHOLD;

    if !should_bundle {
        let resources = selected.iter().try_fold(0u64, |acc, relative| -> Result<u64> {
            Ok(acc.checked_add(fs::metadata(source.join(relative))?.len()).context("资源太大")?)
        })?;
        if host_bytes + resources + 16 * 1024 * 1024 > MAX_EXE {
            bail!("候选 EXE 将超过 Windows 4 GiB 加载边界；需要继续精简运行环境");
        }
    }

    if let Some(parent) = output.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut destination = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&output)
        .context("候选输出已存在，请使用新的候选文件名")?;

    let write_result = (|| -> Result<Index> {
        let mut host = File::open(host_exe)?.take(host_bytes);
        io::copy(&mut host, &mut destination)?;
        let mut result = Index {
            schema: 1,
            host_bytes,
            build_id,
            files: Vec::new(),
        };

        if should_bundle {
            // Always place manifest.json at file index 0 so inventory() reads it in O(1).
            let manifest_offset = destination.stream_position()?;
            let mut manifest_input = File::open(&manifest_path)?;
            let manifest_bytes = io::copy(&mut manifest_input, &mut destination)?;
            result.files.push(Entry {
                path: "manifest.json".to_string(),
                offset: manifest_offset,
                bytes: manifest_bytes,
            });

            let bundle_offset = destination.stream_position()?;
            {
                let writer = BoundedWriter {
                    inner: &mut destination,
                    position: bundle_offset,
                    limit: MAX_EXE - 16 * 1024 * 1024,
                };
                let gz = GzEncoder::new(writer, Compression::fast());
                let mut archive = tar::Builder::new(gz);
                archive.follow_symlinks(false);
                for node in &nodes {
                    let (rel_path, is_dir) = match node {
                        SourceNode::Dir(p) => (p, true),
                        SourceNode::File(p) if p == Path::new("manifest.json") => continue,
                        SourceNode::File(p) => (p, false),
                    };
                    let name = rel_path.to_str().context("资源名称必须 UTF-8")?.replace('\\', "/");
                    safe_relative(&name)?;
                    let full_path = source.join(rel_path);
                    let metadata = fs::symlink_metadata(&full_path)?;
                    let mtime = metadata
                        .modified()
                        .unwrap_or(UNIX_EPOCH)
                        .duration_since(UNIX_EPOCH)
                        .unwrap_or_default()
                        .as_secs();
                    let mut header = tar::Header::new_gnu();
                    header.set_uid(0);
                    header.set_gid(0);
                    header.set_mtime(mtime);
                    if is_dir {
                        header.set_entry_type(tar::EntryType::Directory);
                        header.set_size(0);
                        header.set_mode(0o755);
                        header.set_cksum();
                        archive.append_data(&mut header, &name, io::empty())?;
                    } else {
                        let executable = rel_path
                            .extension()
                            .and_then(|e| e.to_str())
                            .is_some_and(|e| matches!(e.to_ascii_lowercase().as_str(), "exe" | "dll" | "bat" | "cmd" | "sh"));
                        header.set_entry_type(tar::EntryType::Regular);
                        header.set_size(metadata.len());
                        header.set_mode(if executable { 0o755 } else { 0o644 });
                        header.set_cksum();
                        archive.append_data(&mut header, &name, File::open(&full_path)?)?;
                    }
                }
                let gz = archive.into_inner()?;
                gz.finish()?;
            }
            let bundle_end = destination.stream_position()?;
            result.files.push(Entry {
                path: BUNDLE_ARCHIVE.to_string(),
                offset: bundle_offset,
                bytes: bundle_end - bundle_offset,
            });
        } else {
            // Keep manifest.json at file index 0 when present, preserving deterministic order for all others.
            selected.sort_by(|a, b| {
                let a_manifest = a == Path::new("manifest.json");
                let b_manifest = b == Path::new("manifest.json");
                b_manifest.cmp(&a_manifest).then_with(|| a.cmp(b))
            });
            for relative in selected {
                let name = relative.to_str().context("资源名称必须 UTF-8")?.replace('\\', "/");
                safe_relative(&name)?;
                let offset = destination.stream_position()?;
                let mut input = File::open(source.join(&relative))?;
                let bytes = io::copy(&mut input, &mut destination)?;
                result.files.push(Entry { path: name, offset, bytes });
            }
        }

        let offset = destination.stream_position()?;
        let body = serde_json::to_vec(&result)?;
        if offset + body.len() as u64 + FOOTER > MAX_EXE {
            bail!("候选 EXE 将超过 Windows 4 GiB 加载边界；需要继续精简运行环境");
        }
        destination.write_all(&body)?;
        destination.write_all(&offset.to_le_bytes())?;
        destination.write_all(&(body.len() as u64).to_le_bytes())?;
        destination.write_all(&host_bytes.to_le_bytes())?;
        destination.write_all(MAGIC)?;
        destination.sync_all()?;
        Ok(result)
    })();

    match write_result {
        Ok(result) => {
            println!(
                "已封装 Rust 单 EXE: {} · {} bytes · {} · {} 个离线资源",
                output.display(),
                destination.metadata()?.len(),
                result.build_id,
                result.files.len()
            );
            Ok(())
        }
        Err(error) => {
            drop(destination);
            let _ = fs::remove_file(output);
            Err(error)
        }
    }
}

pub fn inventory() -> Result<serde_json::Value> {
    if let Ok(runtime) = std::env::var("OP13_RUNTIME") {
        return Ok(serde_json::from_reader(File::open(plain_path(Path::new(&runtime))?.join("manifest.json"))?)?);
    }
    let exe = std::env::current_exe()?;
    inventory_from_exe(&exe)
}

fn inventory_from_exe(exe: &Path) -> Result<serde_json::Value> {
    let Some(index) = index(exe)? else {
        return Ok(serde_json::json!({
            "host": "Rust",
            "version": env!("CARGO_PKG_VERSION"),
            "embedded_runtime": false,
            "development": "Use --runtime directory, or package a release with package --source"
        }));
    };
    let entry = index.files.iter().find(|entry| entry.path == "manifest.json").context("缺运行环境清单")?;
    if entry.bytes > 16 * 1024 * 1024 {
        bail!("运行环境清单太大");
    }
    let mut file = File::open(exe)?;
    file.seek(SeekFrom::Start(entry.offset))?;
    let manifest = serde_json::from_reader(file.take(entry.bytes))?;
    Ok(manifest)
}

pub fn ensure_runtime(cache: &Path, mut log: impl FnMut(String)) -> Result<PathBuf> {
    ensure_runtime_cancellable(cache, &AtomicBool::new(false), &mut log)
}

pub(crate) fn ensure_runtime_cancellable(cache: &Path, cancel: &AtomicBool, mut log: impl FnMut(String)) -> Result<PathBuf> {
    check_cancel(cancel)?;
    if let Ok(runtime) = std::env::var("OP13_RUNTIME") {
        let path = strip_verbatim_path(&plain_path(Path::new(&runtime))?.canonicalize()?);
        if !path.join("manifest.json").is_file() {
            bail!("开发运行环境缺 manifest.json");
        }
        return Ok(path);
    }
    let exe = std::env::current_exe()?;
    ensure_runtime_from_exe(&exe, cache, cancel, &mut log)
}

fn runtime_marker_ready(root: &Path, index: &Index) -> bool {
    let marker_path = root.join(".op13-runtime.json");
    let Ok(marker_file) = File::open(&marker_path) else {
        return false;
    };
    let Ok(marker) = serde_json::from_reader::<_, serde_json::Value>(marker_file) else {
        return false;
    };
    if marker["schema"] != 1
        || marker["build_id"].as_str() != Some(index.build_id.as_str())
        || !root.join("manifest.json").is_file()
    {
        return false;
    }
    index.files.iter().filter(|entry| entry.path != BUNDLE_ARCHIVE).all(|entry| {
        fs::metadata(root.join(&entry.path)).is_ok_and(|meta| meta.is_file() && meta.len() == entry.bytes)
    })
}

fn ensure_plain_subdir(root: &Path, rel_path: &Path) -> Result<()> {
    let mut current = root.to_path_buf();
    if let Some(parent) = rel_path.parent() {
        for comp in parent.components() {
            current.push(comp);
            if redirected(&current)? {
                bail!("运行环境缓存包含非法链接目录: {}", current.display());
            }
        }
        fs::create_dir_all(&current)?;
    }
    Ok(())
}

struct CancellableReader<'a, R> {
    inner: R,
    cancel: &'a AtomicBool,
}

impl<R: Read> Read for CancellableReader<'_, R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if self.cancel.load(Ordering::SeqCst) {
            return Err(io::Error::new(io::ErrorKind::Interrupted, "离线环境展开已取消；可重新启动继续"));
        }
        self.inner.read(buf)
    }
}

fn write_cygwin_symlink(target_path: &Path, link_text: &str) -> Result<()> {
    if target_path.exists() || fs::symlink_metadata(target_path).is_ok() {
        clear_win_readonly_system(target_path);
        fs::remove_file(target_path)?;
    }
    #[cfg(windows)]
    {
        let mut content = Vec::with_capacity(14 + link_text.len() * 2);
        content.extend_from_slice(b"!<symlink>\xff\xfe");
        for code in link_text.encode_utf16() {
            content.extend_from_slice(&code.to_le_bytes());
        }
        content.extend_from_slice(&[0, 0]);
        fs::write(target_path, content)?;
        set_win_system_attribute(target_path);
        Ok(())
    }
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(link_text, target_path)?;
        Ok(())
    }
    #[cfg(not(any(windows, unix)))]
    {
        fs::write(target_path, link_text.as_bytes())?;
        Ok(())
    }
}

fn extract_runtime_bundle(
    source: &mut File,
    offset: u64,
    bytes: u64,
    root: &Path,
    cancel: &AtomicBool,
    log: &mut dyn FnMut(String),
) -> Result<()> {
    log(format!("展开离线运行环境包: {BUNDLE_ARCHIVE} · {:.1} MiB", bytes as f64 / 1048576.0));
    source.seek(SeekFrom::Start(offset))?;
    let limited = Read::by_ref(source).take(bytes);
    let cancellable = CancellableReader { inner: limited, cancel };
    let gz = GzDecoder::new(cancellable);
    let mut archive = tar::Archive::new(gz);
    let mut copy_buf = vec![0u8; 256 * 1024];

    for item in archive.entries()? {
        check_cancel(cancel)?;
        let mut item = item.map_err(|err| {
            if cancel.load(Ordering::SeqCst) {
                anyhow::anyhow!("离线环境展开已取消；可重新启动继续")
            } else {
                err.into()
            }
        })?;
        let raw_path = item.path()?;
        let raw_str = raw_path.to_str().context("运行环境归档条目名称必须为 UTF-8")?;
        if raw_str.contains('\\') {
            bail!("资源路径越界: {raw_str}");
        }
        let trimmed = raw_str.strip_prefix("./").unwrap_or(raw_str).trim_end_matches('/');
        if trimmed.is_empty() || trimmed == "." {
            continue;
        }
        safe_relative(trimmed)?;
        let rel_path = Path::new(trimmed);
        ensure_plain_subdir(root, rel_path)?;
        let target = root.join(rel_path);
        if redirected(&target)? {
            bail!("运行环境缓存包含非法链接: {}", target.display());
        }

        match item.header().entry_type() {
            tar::EntryType::Directory => {
                fs::create_dir_all(&target)?;
            }
            tar::EntryType::Regular | tar::EntryType::Continuous => {
                if target.exists() {
                    clear_win_readonly_system(&target);
                    if target.is_dir() {
                        bail!("缓存路径目录/文件冲突: {}", target.display());
                    }
                }
                let file = File::create(&target).with_context(|| format!("创建运行环境文件 {}", target.display()))?;
                let mut writer = BufWriter::with_capacity(256 * 1024, file);
                let mut prefix = [0u8; 10];
                let mut prefix_filled = 0usize;
                loop {
                    check_cancel(cancel)?;
                    let n = item.read(&mut copy_buf).map_err(|err| {
                        if cancel.load(Ordering::SeqCst) {
                            anyhow::anyhow!("离线环境展开已取消；可重新启动继续")
                        } else {
                            err.into()
                        }
                    })?;
                    if n == 0 {
                        break;
                    }
                    if prefix_filled < 10 {
                        let take_n = (10 - prefix_filled).min(n);
                        prefix[prefix_filled..prefix_filled + take_n].copy_from_slice(&copy_buf[..take_n]);
                        prefix_filled += take_n;
                    }
                    writer.write_all(&copy_buf[..n])?;
                }
                writer.flush()?;
                drop(writer);
                if prefix_filled == 10 && &prefix == b"!<symlink>" {
                    set_win_system_attribute(&target);
                }
            }
            tar::EntryType::Symlink => {
                let link = item.link_name()?.context("运行环境符号链接缺目标")?;
                let link_str = link.to_str().context("运行环境符号链接目标必须 UTF-8")?;
                let checked = resolve_safe_tar_symlink(trimmed, link_str)?;
                write_cygwin_symlink(&target, &checked)?;
            }
            tar::EntryType::Link => {
                let link = item.link_name()?.context("运行环境硬链接缺目标")?;
                let link_str = link.to_str().context("运行环境硬链接目标必须 UTF-8")?;
                let link_trimmed = link_str.strip_prefix("./").unwrap_or(link_str);
                safe_relative(link_trimmed)?;
                let link_src = root.join(link_trimmed);
                if redirected(&link_src)? || !link_src.is_file() {
                    bail!("运行环境硬链接源无效: {link_trimmed}");
                }
                if target.exists() {
                    clear_win_readonly_system(&target);
                    fs::remove_file(&target)?;
                }
                if fs::hard_link(&link_src, &target).is_err() {
                    fs::copy(&link_src, &target)?;
                }
            }
            other => {
                bail!("不支持的运行环境归档条目类型 ({other:?}): {trimmed}");
            }
        }
    }
    Ok(())
}

fn ensure_runtime_from_exe(exe: &Path, cache: &Path, cancel: &AtomicBool, log: &mut dyn FnMut(String)) -> Result<PathBuf> {
    check_cancel(cancel)?;
    let index = index(exe)?.context("此开发 EXE 尚未携带离线运行环境，请使用已封装候选或 --runtime")?;
    let cache = plain_path(cache)?;
    fs::create_dir_all(&cache)?;
    let root = plain_path(&cache.join(&index.build_id))?;
    fs::create_dir_all(&root)?;
    let lock_path = plain_path(&root.join(".extract.lock"))?;
    let lock = OpenOptions::new().create(true).truncate(false).read(true).write(true).open(lock_path)?;
    let started = std::time::Instant::now();
    let mut waiting_reported = false;
    loop {
        check_cancel(cancel)?;
        match lock.try_lock_exclusive() {
            Ok(()) => break,
            Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
                if !waiting_reported {
                    log("另一进程正在展开离线环境，等待缓存锁。".into());
                    waiting_reported = true;
                }
                if started.elapsed() > Duration::from_secs(1800) {
                    bail!("等待另一进程展开运行环境超时");
                }
                std::thread::sleep(Duration::from_millis(250));
            }
            Err(error) => return Err(error.into()),
        }
    }

    if runtime_marker_ready(&root, &index) {
        FileExt::unlock(&lock)?;
        return Ok(root);
    }

    let marker = root.join(".op13-runtime.json");
    if marker.exists() {
        let _ = fs::remove_file(&marker);
    }

    let missing: u64 = index
        .files
        .iter()
        .filter(|entry| entry.path == BUNDLE_ARCHIVE || fs::metadata(root.join(&entry.path)).map_or(true, |m| m.len() != entry.bytes))
        .map(|entry| if entry.path == BUNDLE_ARCHIVE { entry.bytes.saturating_mul(2) } else { entry.bytes })
        .sum();
    if fs2::available_space(&root)? < missing + 64 * 1024 * 1024 {
        bail!("运行环境缓存卷还需 {:.2} GiB 空间", missing as f64 / 1073741824.0);
    }

    let mut source = File::open(exe)?;
    for entry in &index.files {
        check_cancel(cancel)?;
        if entry.path == BUNDLE_ARCHIVE {
            extract_runtime_bundle(&mut source, entry.offset, entry.bytes, &root, cancel, log)?;
            continue;
        }
        let target = plain_path(&root.join(&entry.path))?;
        if let Ok(metadata) = fs::metadata(&target) {
            if metadata.len() == entry.bytes && metadata.is_file() {
                continue;
            }
            bail!("缓存资源长度不符: {}，请改用新的缓存目录", target.display());
        }
        log(format!("展开离线资源: {} · {:.1} MiB", entry.path, entry.bytes as f64 / 1048576.0));
        fs::create_dir_all(target.parent().context("无资源父目录")?)?;
        let pending = plain_path(&target.with_file_name(format!("{}.extracting", target.file_name().unwrap().to_string_lossy())))?;
        if pending.exists() {
            fs::remove_file(&pending)?;
        }
        let mut destination = OpenOptions::new().create_new(true).write(true).open(&pending)?;
        source.seek(SeekFrom::Start(entry.offset))?;
        let result = copy_cancellable(&mut Read::by_ref(&mut source).take(entry.bytes), &mut destination, cancel)?;
        if result != entry.bytes {
            bail!("内置资源不完整: {}", entry.path);
        }
        destination.sync_all()?;
        drop(destination);
        fs::rename(pending, &target)?;
    }

    let pending_marker = plain_path(&root.join(".op13-runtime.json.writing"))?;
    let marker_body = serde_json::to_vec_pretty(&serde_json::json!({
        "owner": "op13-rust-desktop",
        "schema": 1,
        "build_id": index.build_id,
        "files": index.files,
    }))?;
    {
        let mut marker_file = OpenOptions::new().create(true).truncate(true).write(true).open(&pending_marker)?;
        marker_file.write_all(&marker_body)?;
        marker_file.sync_all()?;
    }
    fs::rename(pending_marker, &marker)?;
    FileExt::unlock(&lock)?;
    Ok(root)
}

fn check_cancel(cancel: &AtomicBool) -> Result<()> {
    if cancel.load(Ordering::SeqCst) {
        bail!("离线环境展开已取消；可重新启动继续");
    }
    Ok(())
}

fn copy_cancellable(source: &mut impl Read, destination: &mut impl Write, cancel: &AtomicBool) -> Result<u64> {
    let mut buffer = vec![0u8; 1024 * 1024];
    let mut copied = 0u64;
    loop {
        check_cancel(cancel)?;
        let count = source.read(&mut buffer)?;
        if count == 0 {
            return Ok(copied);
        }
        destination.write_all(&buffer[..count])?;
        copied += count as u64;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[cfg(windows)]
    fn package_rejects_an_output_inside_the_canonical_source() {
        let root = std::env::temp_dir().join(format!(
            "op13-package-boundary-{}-{}",
            std::process::id(),
            rand::random::<u64>()
        ));
        fs::create_dir(&root).unwrap();
        let canonical = root.canonicalize().unwrap();
        for (source, output) in [
            (root.clone(), root.join("new/output.exe")),
            (canonical.clone(), root.join("new/output.exe")),
            (root.clone(), canonical.join("new/output.exe")),
        ] {
            let error = build(&source, &output).unwrap_err();
            assert!(format!("{error:#}").contains("EXE 输出必须与运行环境来源分开"));
            assert!(!output.exists());
        }
        fs::remove_dir(&root).unwrap();
    }

    #[test]
    fn resource_paths_reject_escape_and_windows_ads() {
        for path in ["/x", "../x", "qemu/../x", "qemu/x:y", "qemu\\x", "a//b", "a/b.", "a/b "] {
            assert!(safe_relative(path).is_err(), "{path}");
        }
        assert!(safe_relative("qemu/share/bios.bin").is_ok());
        assert!(resolve_safe_tar_symlink("usr/bin/sh", "bash.exe").is_ok());
        assert!(resolve_safe_tar_symlink("usr/bin/sh", "../lib/helper.dll").is_ok());
        assert!(resolve_safe_tar_symlink("usr/bin/sh", "../../../escape").is_err());
        assert!(resolve_safe_tar_symlink("usr/bin/sh", "/etc/passwd").is_err());
    }

    #[test]
    fn extraction_cancellation_stops_between_chunks() {
        let cancelled = AtomicBool::new(false);
        struct StopAfterFirst<'a> {
            cancel: &'a AtomicBool,
            bytes: u64,
        }
        impl Write for StopAfterFirst<'_> {
            fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
                self.bytes += bytes.len() as u64;
                self.cancel.store(true, Ordering::SeqCst);
                Ok(bytes.len())
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        let mut output = StopAfterFirst { cancel: &cancelled, bytes: 0 };
        let result = copy_cancellable(&mut io::repeat(7).take(4 * 1024 * 1024), &mut output, &cancelled);
        assert!(result.is_err());
        assert_eq!(output.bytes, 1024 * 1024);
    }

    #[test]
    fn runtime_bundle_tar_gz_roundtrip_and_o1_cache_reuse() {
        let base = std::env::temp_dir().join(format!(
            "op13-bundle-roundtrip-{}-{}",
            std::process::id(),
            rand::random::<u64>()
        ));
        let host_exe = base.join("host-stub.exe");
        let source_dir = base.join("native-runtime-src");
        let packed_exe = base.join("out/HyperOS-Studio-Native.exe");
        let cache_dir = base.join("cache");
        fs::create_dir_all(&source_dir).unwrap();
        fs::write(&host_exe, b"MZ-FAKE-RUST-HOST-STUB-0123456789").unwrap();

        let build_id = "op13-rust-runtime-20261219-win-native-01";
        fs::write(
            source_dir.join("manifest.json"),
            serde_json::to_vec_pretty(&serde_json::json!({
                "build_id": build_id,
                "backend": "windows-native",
                "guest_integrated": true,
                "wsl": false,
                "qemu": false
            }))
            .unwrap(),
        )
        .unwrap();

        // Create > 32 files plus an empty directory and a Cygwin !<symlink> file to trigger auto runtime-bundle.tar.gz.
        fs::create_dir_all(source_dir.join("usr/empty-dir")).unwrap();
        fs::create_dir_all(source_dir.join("usr/bin")).unwrap();
        let mut cyg_symlink = b"!<symlink>\xff\xfe".to_vec();
        for u in "bash.exe".encode_utf16() {
            cyg_symlink.extend_from_slice(&u.to_le_bytes());
        }
        cyg_symlink.extend_from_slice(&[0, 0]);
        let sh_path = source_dir.join("usr/bin/sh");
        fs::write(&sh_path, &cyg_symlink).unwrap();
        set_win_system_attribute(&sh_path);

        for idx in 0..38 {
            let sub = source_dir.join(format!("tools/module_{:02}/tool_{:02}.bin", idx / 5, idx));
            fs::create_dir_all(sub.parent().unwrap()).unwrap();
            fs::write(&sub, format!("payload-{idx:02}-windows-native").as_bytes()).unwrap();
        }

        build_from_host(&host_exe, &source_dir, &packed_exe).unwrap();

        // Verify manifest.json is file 0 (O(1) inventory) and runtime-bundle.tar.gz is file 1.
        let pkg_index = index(&packed_exe).unwrap().unwrap();
        assert_eq!(pkg_index.build_id, build_id);
        assert_eq!(pkg_index.files.len(), 2);
        assert_eq!(pkg_index.files[0].path, "manifest.json");
        assert_eq!(pkg_index.files[1].path, BUNDLE_ARCHIVE);

        let inv = inventory_from_exe(&packed_exe).unwrap();
        assert_eq!(inv["build_id"], build_id);
        assert_eq!(inv["backend"], "windows-native");

        let mut logs = Vec::new();
        let extracted = ensure_runtime_from_exe(&packed_exe, &cache_dir, &AtomicBool::new(false), &mut |msg| logs.push(msg)).unwrap();
        assert_eq!(logs.len(), 2); // manifest.json + runtime-bundle.tar.gz
        assert!(extracted.join(".op13-runtime.json").is_file());
        assert!(!extracted.join(BUNDLE_ARCHIVE).exists());
        assert!(extracted.join("usr/empty-dir").is_dir());
        assert_eq!(fs::read(extracted.join("usr/bin/sh")).unwrap(), cyg_symlink);
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            let attrs = fs::symlink_metadata(extracted.join("usr/bin/sh")).unwrap().file_attributes();
            assert_ne!(attrs & 0x4, 0, "Cygwin !<symlink> must preserve FILE_ATTRIBUTE_SYSTEM");
        }
        for idx in 0..38 {
            let p = extracted.join(format!("tools/module_{:02}/tool_{:02}.bin", idx / 5, idx));
            assert_eq!(fs::read(p).unwrap(), format!("payload-{idx:02}-windows-native").as_bytes());
        }

        // Second call must hit .op13-runtime.json in O(1) without extracting anything.
        let mut second_logs = Vec::new();
        let reused = ensure_runtime_from_exe(&packed_exe, &cache_dir, &AtomicBool::new(false), &mut |msg| second_logs.push(msg)).unwrap();
        assert_eq!(reused, extracted);
        assert!(second_logs.is_empty());

        // Cleanup test directory (clearing FILE_ATTRIBUTE_SYSTEM first on Windows).
        clear_win_readonly_system(&sh_path);
        clear_win_readonly_system(&extracted.join("usr/bin/sh"));
        fs::remove_dir_all(&base).unwrap();
    }
}
