use anyhow::{bail, Context, Result};
use fs2::FileExt;
use percent_encoding::percent_decode_str;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashSet},
    fs::{self, File, OpenOptions},
    io::{self, BufRead, BufReader, BufWriter, Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc::Sender,
        Arc, Mutex,
    },
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use tiny_http::{Header, Method, Request, Response, Server, StatusCode};

use crate::package::{self, paths_separate as separate};

const GIB: u64 = 1024 * 1024 * 1024;
pub const IMAGE_PARTS: [&str; 5] = ["system", "system_ext", "product", "vendor", "odm"];
const BASE_REQUIRED: [&str; 6] = ["system", "system_ext", "product", "vendor", "odm", "my_product"];
const DONOR_REQUIRED: [&str; 7] = ["system", "system_ext", "product", "vendor", "odm", "mi_ext", "mi_product"];
const BASE_STAGED: [&str; 3] = ["vendor", "odm", "my_product"];
const DONOR_STAGED: [&str; 7] = ["system", "system_ext", "product", "vendor", "odm", "mi_ext", "mi_product"];
const NATIVE_REQUIRED_FILES: [&str; 9] = [
    "tools/python/python.exe",
    "tools/jdk/bin/java.exe",
    "tools/bin/secilc.exe",
    "tools/bin/policytool.exe",
    "tools/bin/patchelf.exe",
    "tools/erofs/mkfs.erofs.exe",
    "usr/bin/bash.exe",
    "guest/guest.py",
    "port/devices/oneplus13/entry.py",
];
const OWNER: &str = "op13-rust-desktop";

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Config {
    pub base: String,
    pub donor: String,
    pub out: String,
    pub cache: String,
    pub memory_mb: u32,
    pub cpus: u32,
    pub keep_work: bool,
    pub accelerator: String,
    #[serde(default)]
    pub security_patch_date: Option<String>,
}

impl Default for Config {
    fn default() -> Self {
        let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
        let seconds = now();
        let threads = std::thread::available_parallelism().map_or(4, |v| v.get() as u32).min(16);
        let memory_mb = default_memory();
        Self {
            base: String::new(),
            donor: String::new(),
            out: cwd.join(format!("OP13-{seconds}")).to_string_lossy().into_owned(),
            cache: cwd.join("OP13-runtime-cache").to_string_lossy().into_owned(),
            memory_mb,
            cpus: threads,
            keep_work: false,
            accelerator: "auto".into(),
            security_patch_date: None,
        }
    }
}

fn default_memory() -> u32 {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
        let mut status: MEMORYSTATUSEX = std::mem::zeroed();
        status.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        if GlobalMemoryStatusEx(&mut status) != 0 {
            let total = status.ullTotalPhys / 1048576;
            let free = status.ullAvailPhys / 1048576;
            return (total / 2).min(free.saturating_sub(2048) / 512 * 512).clamp(2048, 12288) as u32;
        }
    }
    4096
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Build,
    Diagnose,
    Estimate,
    Resume,
}

#[derive(Clone, Debug)]
pub enum Event {
    Log(String),
    Phase(String),
    SecurityPatch(Value),
    Finished { success: bool, message: String },
    Space { used: u64, remaining: u64, reclaimable: u64 },
    Artifact { path: String, bytes: u64 },
}

#[derive(Clone, Debug, Serialize, Deserialize, Default)]
struct Usage {
    logical_bytes: u64,
    allocated_bytes: u64,
    files: u64,
    largest_carrier_bytes: u64,
    newest_modified_ns: u128,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct InputRow {
    label: String,
    partition: String,
    path: String,
    usage: Usage,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct Estimate {
    schema: u32,
    inputs: Vec<InputRow>,
    import_logical_bytes: u64,
    import_allocated_estimate: u64,
    target_logical_bytes: u64,
    largest_target_bytes: u64,
    largest_carrier_bytes: u64,
    copy_up_budget_bytes: u64,
    temporary_budget_bytes: u64,
    exported_images_budget_bytes: u64,
    peak_job_plus_images_bytes: u64,
    recommended_free_bytes: u64,
    sparse_work_capacity_bytes: u64,
    basis: String,
    full_rom_peak_calibrated: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct Job {
    schema: u32,
    owner: String,
    job_id: String,
    runtime_build_id: String,
    #[serde(default)]
    pending_runtime_build_id: Option<String>,
    #[serde(default)]
    resume_constraints: Value,
    status: String,
    action: String,
    config: Config,
    created_at: u64,
    updated_at: u64,
    transfers: BTreeMap<String, u64>,
    #[serde(default)]
    next_export: u64,
    #[serde(default)]
    input_requests: u64,
    #[serde(default)]
    imported_bytes: u64,
    #[serde(default)]
    imported_complete: bool,
    #[serde(default)]
    guest_ready: bool,
    #[serde(default)]
    guest_finished: Option<String>,
    #[serde(default)]
    peak_host_allocated_bytes: u64,
    #[serde(default)]
    peak_host_logical_bytes: u64,
    #[serde(default)]
    peak_guest_work_bytes: u64,
    #[serde(default)]
    accelerator: Option<String>,
    #[serde(default)]
    attempts: Vec<Value>,
    #[serde(default)]
    estimate: Option<Estimate>,
    #[serde(default)]
    errors: Vec<String>,
    #[serde(default)]
    cleanup: Option<Value>,
    #[serde(default)]
    last_guest_space: Option<Value>,
    #[serde(default)]
    security_patch: Option<Value>,
}

#[derive(Clone)]
struct ContextState {
    out: PathBuf,
    job: Arc<Mutex<Job>>,
    tx: Sender<Event>,
    log: Arc<Mutex<File>>,
    events_log: Arc<Mutex<Option<BufWriter<File>>>>,
    cancel: Arc<AtomicBool>,
    server_stop: Arc<AtomicBool>,
    in_flight: Arc<Mutex<HashSet<String>>>,
    host_failure: Arc<Mutex<Option<String>>>,
    work_sample_cache: Arc<Mutex<(Option<Instant>, Usage)>>,
}

struct NativeWorkspace {
    work_dir: PathBuf,
    tmp_dir: PathBuf,
    external_ntfs_work: bool,
}

fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs()
}

fn hidden_command(path: &Path) -> Command {
    let mut command = Command::new(path);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    command
}

#[cfg(windows)]
pub(crate) fn is_ntfs_volume(path: &Path) -> bool {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::{GetVolumeInformationW, GetVolumePathNameW};

    let absolute = std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf());
    let cleaned = absolute.to_string_lossy().replace('/', "\\");
    let stripped = if let Some(unc) = cleaned.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{unc}")
    } else {
        cleaned.strip_prefix(r"\\?\").unwrap_or(&cleaned).to_string()
    };
    let input_wide: Vec<u16> = std::ffi::OsStr::new(&stripped)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();

    let mut vol_root = vec![0u16; 264];
    let ok = unsafe { GetVolumePathNameW(input_wide.as_ptr(), vol_root.as_mut_ptr(), vol_root.len() as u32) };
    if ok == 0 {
        return false;
    }

    let mut fs_name = vec![0u16; 64];
    let mut serial = 0u32;
    let mut max_comp = 0u32;
    let mut flags = 0u32;
    let ok_info = unsafe {
        GetVolumeInformationW(
            vol_root.as_ptr(),
            std::ptr::null_mut(),
            0,
            &mut serial,
            &mut max_comp,
            &mut flags,
            fs_name.as_mut_ptr(),
            fs_name.len() as u32,
        )
    };
    if ok_info == 0 {
        return false;
    }
    let nul_pos = fs_name.iter().position(|&c| c == 0).unwrap_or(fs_name.len());
    let fs_str = String::from_utf16_lossy(&fs_name[..nul_pos]);
    fs_str.eq_ignore_ascii_case("NTFS")
}

#[cfg(not(windows))]
pub(crate) fn is_ntfs_volume(_path: &Path) -> bool {
    true
}

#[cfg(windows)]
#[repr(C)]
struct IoStatusBlock {
    status_or_pointer: *mut core::ffi::c_void,
    information: usize,
}

#[cfg(windows)]
#[link(name = "ntdll")]
extern "system" {
    fn NtSetInformationFile(
        file_handle: *mut core::ffi::c_void,
        io_status_block: *mut IoStatusBlock,
        file_information: *const core::ffi::c_void,
        length: u32,
        file_information_class: u32,
    ) -> i32;
    fn NtQueryInformationFile(
        file_handle: *mut core::ffi::c_void,
        io_status_block: *mut IoStatusBlock,
        file_information: *mut core::ffi::c_void,
        length: u32,
        file_information_class: u32,
    ) -> i32;
}

#[cfg(windows)]
pub(crate) fn enable_ntfs_case_sensitivity(dir: &Path) -> bool {
    use std::os::windows::{fs::OpenOptionsExt, io::AsRawHandle};
    use windows_sys::Win32::Storage::FileSystem::{
        FILE_FLAG_BACKUP_SEMANTICS, FILE_READ_ATTRIBUTES, FILE_SHARE_DELETE, FILE_SHARE_READ,
        FILE_SHARE_WRITE, FILE_WRITE_ATTRIBUTES,
    };

    #[repr(C)]
    struct FileCaseSensitiveInfo {
        flags: u32,
    }

    const FILE_CASE_SENSITIVE_INFORMATION: u32 = 71;
    const FILE_CS_FLAG_CASE_SENSITIVE_DIR: u32 = 0x0000_0001;
    const FILE_DELETE_CHILD: u32 = 0x0000_0040;
    const SYNCHRONIZE_RIGHT: u32 = 0x0010_0000;
    const GENERIC_READ_WRITE: u32 = 0x8000_0000 | 0x4000_0000;

    if !dir.is_dir() {
        return false;
    }
    let share = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;

    let query_enabled = || -> bool {
        let Ok(file) = OpenOptions::new()
            .access_mode(FILE_READ_ATTRIBUTES | SYNCHRONIZE_RIGHT)
            .share_mode(share)
            .custom_flags(FILE_FLAG_BACKUP_SEMANTICS)
            .open(dir)
        else {
            return false;
        };
        let mut iosb = IoStatusBlock {
            status_or_pointer: std::ptr::null_mut(),
            information: 0,
        };
        let mut info = FileCaseSensitiveInfo { flags: 0 };
        let status = unsafe {
            NtQueryInformationFile(
                file.as_raw_handle() as *mut core::ffi::c_void,
                &mut iosb,
                &mut info as *mut _ as *mut core::ffi::c_void,
                std::mem::size_of::<FileCaseSensitiveInfo>() as u32,
                FILE_CASE_SENSITIVE_INFORMATION,
            )
        };
        status >= 0 && (info.flags & FILE_CS_FLAG_CASE_SENSITIVE_DIR) != 0
    };

    if query_enabled() {
        return true;
    }

    let try_enable = || -> bool {
        for access in [
            FILE_DELETE_CHILD | FILE_WRITE_ATTRIBUTES | FILE_READ_ATTRIBUTES | SYNCHRONIZE_RIGHT,
            GENERIC_READ_WRITE | FILE_DELETE_CHILD | SYNCHRONIZE_RIGHT,
            FILE_WRITE_ATTRIBUTES | FILE_READ_ATTRIBUTES | SYNCHRONIZE_RIGHT,
        ] {
            let Ok(file) = OpenOptions::new()
                .access_mode(access)
                .share_mode(share)
                .custom_flags(FILE_FLAG_BACKUP_SEMANTICS)
                .open(dir)
            else {
                continue;
            };
            let mut iosb = IoStatusBlock {
                status_or_pointer: std::ptr::null_mut(),
                information: 0,
            };
            let info = FileCaseSensitiveInfo {
                flags: FILE_CS_FLAG_CASE_SENSITIVE_DIR,
            };
            let status = unsafe {
                NtSetInformationFile(
                    file.as_raw_handle() as *mut core::ffi::c_void,
                    &mut iosb,
                    &info as *const _ as *const core::ffi::c_void,
                    std::mem::size_of::<FileCaseSensitiveInfo>() as u32,
                    FILE_CASE_SENSITIVE_INFORMATION,
                )
            };
            if status >= 0 && query_enabled() {
                return true;
            }
        }
        false
    };

    if try_enable() {
        return true;
    }

    // On non-system NTFS data drives (D:\, E:\, F:\), inherited root DACLs omit
    // FILE_DELETE_CHILD for non-elevated users even on directories they own.
    // As directory creator/owner (implicit WRITE_DAC), grant inheritable Full Control
    // to the current user once, then retry NtSetInformationFile(71).
    let icacls = Path::new(r"C:\Windows\System32\icacls.exe");
    if icacls.is_file() {
        if let Ok(user) = std::env::var("USERNAME") {
            let clean_dir = package::strip_verbatim_path(dir);
            let _ = hidden_command(icacls)
                .arg(&clean_dir)
                .args(["/grant", &format!("{user}:(OI)(CI)F"), "/Q"])
                .output();
            if try_enable() {
                return true;
            }
        }
    }
    false
}

#[cfg(not(windows))]
pub(crate) fn enable_ntfs_case_sensitivity(dir: &Path) -> bool {
    dir.is_dir()
}

#[cfg(windows)]
fn fixed_drive_candidates() -> Vec<(char, PathBuf, u64)> {
    use windows_sys::Win32::Storage::FileSystem::{GetDriveTypeW, GetLogicalDrives};
    const DRIVE_FIXED: u32 = 3;

    let mask = unsafe { GetLogicalDrives() };
    let mut drives = Vec::new();
    for bit in 2..26u32 {
        if (mask & (1u32 << bit)) == 0 {
            continue;
        }
        let letter = (b'A' + bit as u8) as char;
        let root_str = format!("{letter}:\\");
        let wide: Vec<u16> = root_str.encode_utf16().chain(std::iter::once(0)).collect();
        let kind = unsafe { GetDriveTypeW(wide.as_ptr()) };
        if kind != DRIVE_FIXED {
            continue;
        }
        let root_path = PathBuf::from(&root_str);
        if let Ok(free) = fs2::available_space(&root_path) {
            drives.push((letter, root_path, free));
        }
    }
    // Prefer non-C: fixed drives with maximum available space first, falling back to C: if needed.
    drives.sort_by(|a, b| (b.0 != 'C', b.2).cmp(&(a.0 != 'C', a.2)));
    drives
}

#[cfg(not(windows))]
fn fixed_drive_candidates() -> Vec<(char, PathBuf, u64)> {
    Vec::new()
}

fn absolute_directory(path: &str) -> Result<PathBuf> {
    if path.trim().is_empty() {
        bail!("目录不能为空");
    }
    let path = package::plain_path(Path::new(path))?;
    if !path.is_dir() {
        bail!("已解包输入目录不存在: {}", path.display());
    }
    Ok(package::strip_verbatim_path(&path.canonicalize()?))
}

fn profile(root: &Path) -> Result<(PathBuf, &'static str, &'static str)> {
    if root.join("DNA_config").is_dir() {
        Ok((package::plain_path(&root.join("DNA_config"))?, "_contexts.txt", "_fsconfig.txt"))
    } else if root.join("config").is_dir() {
        Ok((package::plain_path(&root.join("config"))?, "_file_contexts", "_fs_config"))
    } else {
        bail!("缺少 DNA_config 或 config: {}", root.display())
    }
}

fn validate_inputs(config: &Config) -> Result<(PathBuf, PathBuf)> {
    let base = absolute_directory(&config.base)?;
    let donor = absolute_directory(&config.donor)?;
    if !separate(&base, &donor) {
        bail!("两份 ROM 输入必须是相互独立的目录");
    }
    for (label, root, required) in [
        ("ColorOS17", &base, &BASE_REQUIRED[..]),
        ("小米 HyperOS 4", &donor, &DONOR_REQUIRED[..]),
    ] {
        let (metadata, contexts, fsconfig) = profile(root)?;
        for part in required {
            let tree = package::plain_path(&root.join(part))?;
            if !tree.is_dir() {
                bail!("{label} 缺已解包分区: {part}");
            }
            for suffix in [contexts, fsconfig] {
                let path = package::plain_path(&metadata.join(format!("{part}{suffix}")))?;
                if !path.is_file() {
                    bail!("{label} 缺分区 metadata: {}", path.display());
                }
            }
        }
        let final_parts: &[&str] = if label == "ColorOS17" {
            &["vendor", "odm"]
        } else {
            &["system", "system_ext", "product"]
        };
        for part in final_parts {
            let options = package::plain_path(&metadata.join(format!("{part}_fs_options")))?;
            if !options.is_file() {
                bail!("{label} 缺源 filesystem UUID/options: {}", options.display());
            }
        }
    }
    Ok((base, donor))
}

fn staged_roots(base: &Path, donor: &Path) -> Result<Vec<(String, String, PathBuf)>> {
    let mut roots = Vec::new();
    for (label, root, staged) in [
        ("base", base, &BASE_STAGED[..]),
        ("donor", donor, &DONOR_STAGED[..]),
    ] {
        for part in staged {
            roots.push((label.into(), (*part).to_string(), root.join(part)));
        }
        let (metadata, _, _) = profile(root)?;
        roots.push((label.into(), metadata.file_name().unwrap().to_string_lossy().into_owned(), metadata));
    }
    Ok(roots)
}

fn selected_roots(base: &Path, donor: &Path) -> Result<Vec<(String, String, PathBuf)>> {
    let mut roots = Vec::new();
    for (label, root, required) in [
        ("base", base, &BASE_REQUIRED[..]),
        ("donor", donor, &DONOR_REQUIRED[..]),
    ] {
        for part in required {
            roots.push((label.into(), (*part).to_string(), root.join(part)));
        }
        if label == "base" {
            for part in ["vendor_dlkm", "system_dlkm"] {
                if root.join(part).exists() {
                    roots.push((label.into(), part.into(), package::plain_path(&root.join(part))?));
                }
            }
        }
        let (metadata, _, _) = profile(root)?;
        roots.push((label.into(), metadata.file_name().unwrap().to_string_lossy().into_owned(), metadata));
    }
    Ok(roots)
}

pub(crate) fn allocated_size(path: &Path, _logical: u64) -> Result<u64> {
    #[cfg(windows)]
    {
        use std::os::windows::{fs::OpenOptionsExt, io::AsRawHandle};
        use windows_sys::Win32::Storage::FileSystem::{
            FileStandardInfo, GetFileInformationByHandleEx, FILE_READ_ATTRIBUTES, FILE_SHARE_DELETE,
            FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_STANDARD_INFO,
        };
        let file = OpenOptions::new()
            .access_mode(FILE_READ_ATTRIBUTES)
            .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE)
            .open(path)?;
        let mut info: FILE_STANDARD_INFO = unsafe { std::mem::zeroed() };
        let ok = unsafe {
            GetFileInformationByHandleEx(
                file.as_raw_handle() as _,
                FileStandardInfo,
                &mut info as *mut _ as _,
                std::mem::size_of::<FILE_STANDARD_INFO>() as u32,
            )
        };
        if ok == 0 {
            return Err(io::Error::last_os_error().into());
        }
        Ok(info.AllocationSize.max(0) as u64)
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        Ok(fs::symlink_metadata(path)?.blocks() * 512)
    }
    #[cfg(not(any(windows, unix)))]
    {
        Ok((_logical + 4095) / 4096 * 4096)
    }
}

fn scan_tree(root: &Path, cancel: &AtomicBool) -> Result<Usage> {
    scan_paths(vec![root.to_path_buf()], cancel, false)
}

fn record_file_usage(
    usage: &mut Usage,
    path_for_alloc: &Path,
    file_name: &std::ffi::OsStr,
    metadata: &fs::Metadata,
    active_output: bool,
) -> Result<()> {
    let len = metadata.len();
    #[cfg(windows)]
    let allocated = {
        use std::os::windows::fs::MetadataExt;
        if (metadata.file_attributes() & (0x200 | 0x800)) != 0 {
            match allocated_size(path_for_alloc, len) {
                Ok(allocated) => allocated,
                Err(error)
                    if active_output
                        && error
                            .downcast_ref::<io::Error>()
                            .is_some_and(|error| error.kind() == io::ErrorKind::NotFound) =>
                {
                    return Ok(());
                }
                Err(error) => {
                    return Err(error).with_context(|| format!("读取磁盘分配 {}", path_for_alloc.display()));
                }
            }
        } else if len == 0 {
            0
        } else {
            (len + 4095) & !4095
        }
    };
    #[cfg(not(windows))]
    let allocated = match allocated_size(path_for_alloc, len) {
        Ok(allocated) => allocated,
        Err(error)
            if active_output
                && error
                    .downcast_ref::<io::Error>()
                    .is_some_and(|error| error.kind() == io::ErrorKind::NotFound) =>
        {
            return Ok(());
        }
        Err(error) => return Err(error).with_context(|| format!("读取磁盘分配 {}", path_for_alloc.display())),
    };
    usage.logical_bytes += len;
    usage.allocated_bytes += allocated;
    usage.files += 1;
    if Path::new(file_name)
        .extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case("apk") || ext.eq_ignore_ascii_case("jar"))
    {
        usage.largest_carrier_bytes = usage.largest_carrier_bytes.max(len);
    }
    if let Ok(modified) = metadata.modified() {
        usage.newest_modified_ns = usage
            .newest_modified_ns
            .max(modified.duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos());
    }
    Ok(())
}

fn scan_paths(pending: Vec<PathBuf>, cancel: &AtomicBool, active_output: bool) -> Result<Usage> {
    let mut usage = Usage::default();
    let mut dir_stack: Vec<PathBuf> = Vec::new();
    for path in pending {
        if cancel.load(Ordering::SeqCst) {
            bail!("已取消输入扫描");
        }
        // Output transfers atomically rename .receiving files while sampling is
        // in progress. A vanished entry is counted at its next stable name on
        // the next sample; source-input scans still require every queued entry.
        let metadata = match fs::symlink_metadata(&path) {
            Ok(metadata) => metadata,
            Err(error) if active_output && error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error).with_context(|| format!("读取空间条目 {}", path.display())),
        };
        if metadata.file_type().is_symlink() {
            continue;
        }
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            if (metadata.file_attributes() & 0x400) != 0 {
                if active_output {
                    continue;
                }
                bail!("输入含不支持的目录联接: {}", path.display());
            }
        }
        #[cfg(not(windows))]
        if package::redirected(&path)? {
            if active_output {
                continue;
            }
            bail!("输入含不支持的目录联接: {}", path.display());
        }
        if metadata.is_dir() {
            dir_stack.push(path);
        } else if metadata.is_file() {
            let name = path.file_name().unwrap_or_default();
            record_file_usage(&mut usage, &path, name, &metadata, active_output)?;
        } else if !active_output {
            bail!("输入含特殊文件: {}", path.display());
        }
    }

    while let Some(dir) = dir_stack.pop() {
        if cancel.load(Ordering::SeqCst) {
            bail!("已取消输入扫描");
        }
        let entries = match fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(error) if active_output && error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error).with_context(|| format!("枚举空间目录 {}", dir.display())),
        };
        for item in entries {
            let entry = match item {
                Ok(entry) => entry,
                Err(error) if active_output && error.kind() == io::ErrorKind::NotFound => continue,
                Err(error) => return Err(error).with_context(|| format!("枚举空间条目 {}", dir.display())),
            };
            let ft = match entry.file_type() {
                Ok(ft) => ft,
                Err(error) if active_output && error.kind() == io::ErrorKind::NotFound => continue,
                Err(error) => return Err(error).with_context(|| format!("读取条目类型 {}", entry.path().display())),
            };
            if ft.is_symlink() {
                continue;
            }
            let meta = match entry.metadata() {
                Ok(meta) => meta,
                Err(error) if active_output && error.kind() == io::ErrorKind::NotFound => continue,
                Err(error) => return Err(error).with_context(|| format!("读取空间条目 {}", entry.path().display())),
            };
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                if (meta.file_attributes() & 0x400) != 0 {
                    if active_output {
                        continue;
                    }
                    bail!("输入含不支持的目录联接: {}", entry.path().display());
                }
            }
            #[cfg(not(windows))]
            if package::redirected(&entry.path())? {
                if active_output {
                    continue;
                }
                bail!("输入含不支持的目录联接: {}", entry.path().display());
            }
            if ft.is_dir() {
                dir_stack.push(entry.path());
            } else if ft.is_file() {
                let file_name = entry.file_name();
                #[cfg(windows)]
                {
                    use std::os::windows::fs::MetadataExt;
                    if (meta.file_attributes() & (0x200 | 0x800)) != 0 {
                        let full = entry.path();
                        record_file_usage(&mut usage, &full, &file_name, &meta, active_output)?;
                    } else {
                        record_file_usage(&mut usage, Path::new(""), &file_name, &meta, active_output)?;
                    }
                }
                #[cfg(not(windows))]
                {
                    let full = entry.path();
                    record_file_usage(&mut usage, &full, &file_name, &meta, active_output)?;
                }
            } else if !active_output {
                bail!("输入含特殊文件: {}", entry.path().display());
            }
        }
    }
    Ok(usage)
}

/// Handle-free directory walk using cached WIN32_FIND_DATAW metadata so active
/// worker subdirectories are never blocked from RemoveDirectoryW (WinError 145).
fn scan_work_dir_fast(root: &Path) -> Usage {
    let mut usage = Usage::default();
    if !root.is_dir() {
        return usage;
    }
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let Ok(ft) = entry.file_type() else {
                continue;
            };
            if ft.is_symlink() {
                continue;
            }
            let Ok(meta) = entry.metadata() else {
                continue;
            };
            #[cfg(windows)]
            let attrs = {
                use std::os::windows::fs::MetadataExt;
                meta.file_attributes()
            };
            #[cfg(windows)]
            if (attrs & 0x400) != 0 {
                continue;
            }
            if ft.is_dir() {
                #[cfg(not(windows))]
                if package::redirected(&entry.path()).unwrap_or(true) {
                    continue;
                }
                stack.push(entry.path());
            } else if ft.is_file() {
                let len = meta.len();
                usage.logical_bytes += len;
                #[cfg(windows)]
                {
                    if (attrs & (0x200 | 0x800)) != 0 {
                        usage.allocated_bytes += allocated_size(&entry.path(), len)
                            .unwrap_or_else(|_| if len == 0 { 0 } else { (len + 4095) & !4095 });
                    } else {
                        usage.allocated_bytes += if len == 0 { 0 } else { (len + 4095) & !4095 };
                    }
                }
                #[cfg(not(windows))]
                {
                    usage.allocated_bytes += if len == 0 { 0 } else { (len + 4095) & !4095 };
                }
                usage.files += 1;
            }
        }
    }
    usage
}

fn estimate(config: &Config, cancel: &AtomicBool, mut log: impl FnMut(String)) -> Result<Estimate> {
    let (base, donor) = validate_inputs(config)?;
    let roots = staged_roots(&base, &donor)?;
    for (label, partition, _) in &roots {
        log(format!("扫描 {label}/{partition}"));
    }
    let scanned: Vec<Result<InputRow>> = std::thread::scope(|scope| {
        let handles: Vec<_> = roots
            .into_iter()
            .map(|(label, partition, path)| {
                scope.spawn(move || -> Result<InputRow> {
                    let usage = scan_tree(&path, cancel)?;
                    Ok(InputRow {
                        label,
                        partition,
                        path: path.to_string_lossy().into_owned(),
                        usage,
                    })
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|handle| handle.join().map_err(|_| anyhow::anyhow!("分区空间扫描线程异常退出"))?)
            .collect()
    });
    let mut rows = Vec::with_capacity(scanned.len());
    for row in scanned {
        let row = row?;
        log(format!(
            "{}/{}: {:.2} GiB 逻辑 · {:.2} GiB 实际分配 · {} 文件",
            row.label,
            row.partition,
            row.usage.logical_bytes as f64 / GIB as f64,
            row.usage.allocated_bytes as f64 / GIB as f64,
            row.usage.files
        ));
        rows.push(row);
    }
    let import_logical_bytes = rows.iter().map(|r| r.usage.logical_bytes).sum();
    let import_allocated_estimate = rows
        .iter()
        .map(|r| r.usage.allocated_bytes.max(r.usage.logical_bytes + r.usage.files * 4096))
        .sum::<u64>();
    let targets: Vec<&InputRow> = rows
        .iter()
        .filter(|row| {
            (row.label == "base" && ["vendor", "odm"].contains(&row.partition.as_str()))
                || (row.label == "donor" && ["system", "system_ext", "product"].contains(&row.partition.as_str()))
        })
        .collect();
    let target_logical_bytes = targets.iter().map(|row| row.usage.logical_bytes).sum::<u64>();
    let largest_target_bytes = targets.iter().map(|row| row.usage.logical_bytes).max().unwrap_or(0);
    let largest_carrier_bytes = rows.iter().map(|row| row.usage.largest_carrier_bytes).max().unwrap_or(0);
    let copy_up_budget_bytes = target_logical_bytes * 20 / 100 + GIB;
    let temporary_budget_bytes = (largest_carrier_bytes * 12).max(3 * GIB);
    let exported_images_budget_bytes = target_logical_bytes + GIB;
    let peak_job_plus_images_bytes =
        import_allocated_estimate + copy_up_budget_bytes + temporary_budget_bytes + exported_images_budget_bytes;
    let recommended_free_bytes = (peak_job_plus_images_bytes * 115 / 100 + GIB - 1) / GIB * GIB;
    let sparse_work_capacity_bytes = 0;
    Ok(Estimate {
        schema: 1,
        inputs: rows,
        import_logical_bytes,
        import_allocated_estimate,
        target_logical_bytes,
        largest_target_bytes,
        largest_carrier_bytes,
        copy_up_budget_bytes,
        temporary_budget_bytes,
        exported_images_budget_bytes,
        peak_job_plus_images_bytes,
        recommended_free_bytes,
        sparse_work_capacity_bytes,
        basis: "Windows 原生直通：仅暂存 PROJECT_MAP 所需分区（跳过 base/system、system_ext、product 冗余拷贝）+ 原地补丁20%增量预算 + 最大APK/JAR×12或3GiB解包暂存 + EROFS直出镜像预算（零 qcow2 虚拟盘、零 HTTP 镜像在途中转）+ 15%安全余量".into(),
        full_rom_peak_calibrated: false,
    })
}

impl ContextState {
    fn emit(&self, event: Event) {
        let _ = self.tx.send(event);
    }
    fn log(&self, text: impl Into<String>) {
        let text = text.into();
        let result = self.log.lock().map_err(|_| "日志锁异常".to_string()).and_then(|mut output| {
            writeln!(output, "{text}")
                .and_then(|_| output.flush())
                .map_err(|error| format!("日志写入失败: {error}"))
        });
        if let Err(error) = result {
            self.mark_failure(error.clone());
            self.emit(Event::Log(error));
        }
        self.emit(Event::Log(text));
    }
    fn log_batch(&self, lines: &[String]) {
        if lines.is_empty() {
            return;
        }
        let result = self.log.lock().map_err(|_| "日志锁异常".to_string()).and_then(|mut output| {
            let mut buf = String::with_capacity(lines.iter().map(|s| s.len() + 1).sum());
            for line in lines {
                buf.push_str(line);
                buf.push('\n');
            }
            output
                .write_all(buf.as_bytes())
                .and_then(|_| output.flush())
                .map_err(|error| format!("日志写入失败: {error}"))
        });
        if let Err(error) = result {
            self.mark_failure(error.clone());
            self.emit(Event::Log(error));
        }
        for line in lines {
            self.emit(Event::Log(line.clone()));
        }
    }
    fn append_event(&self, event: &Value, flush_now: bool) -> Result<()> {
        let mut guard = self.events_log.lock().map_err(|_| anyhow::anyhow!("事件日志锁异常"))?;
        if guard.is_none() {
            let event_path = package::plain_path(&self.out.join("events.jsonl"))?;
            let file = OpenOptions::new().create(true).append(true).open(event_path)?;
            *guard = Some(BufWriter::with_capacity(64 * 1024, file));
        }
        if let Some(writer) = guard.as_mut() {
            serde_json::to_writer(&mut *writer, event)?;
            writer.write_all(b"\n")?;
            if flush_now {
                writer.flush()?;
            }
        }
        Ok(())
    }
    fn flush_events(&self) {
        if let Ok(mut guard) = self.events_log.lock() {
            if let Some(writer) = guard.as_mut() {
                let _ = writer.flush();
            }
        }
    }
    fn save(&self) -> Result<()> {
        let mut job = self.job.lock().map_err(|_| anyhow::anyhow!("作业状态锁异常"))?;
        job.updated_at = now();
        let pending = package::plain_path(&self.out.join("job.json.writing"))?;
        let mut output = OpenOptions::new()
            .create(true)
            .truncate(true)
            .write(true)
            .open(&pending)
            .context("无法创建待写作业状态 job.json.writing")?;
        serde_json::to_writer_pretty(&mut output, &*job).context("无法序列化作业状态")?;
        output.write_all(b"\n").context("无法写入作业状态")?;
        output.sync_all().context("无法同步作业状态到磁盘")?;
        drop(output);
        let target = package::plain_path(&self.out.join("job.json"))?;
        replace_job_state(&pending, &target).context("无法原子替换 job.json；旧状态和待写文件均保留")?;
        Ok(())
    }
    fn error(&self, error: impl Into<String>) {
        let error = error.into();
        self.log(format!("错误: {error}"));
        if let Ok(mut job) = self.job.lock() {
            job.errors.push(error);
        }
    }
    fn mark_failure(&self, error: impl Into<String>) {
        if let Ok(mut failure) = self.host_failure.lock() {
            if failure.is_none() {
                *failure = Some(error.into());
            }
        }
    }
    fn check_host(&self) -> Result<()> {
        if let Some(error) = self
            .host_failure
            .lock()
            .map_err(|_| anyhow::anyhow!("宿主状态锁异常"))?
            .as_ref()
        {
            bail!("宿主收尾失败: {error}");
        }
        Ok(())
    }
}

fn replace_job_state(pending: &Path, target: &Path) -> io::Result<()> {
    let started = Instant::now();
    loop {
        match fs::rename(pending, target) {
            Ok(()) => return Ok(()),
            Err(error) => {
                // Windows readers may temporarily omit FILE_SHARE_DELETE.
                // Retry the same atomic replacement; never remove the old state.
                let sharing_conflict = cfg!(windows) && matches!(error.raw_os_error(), Some(5 | 32 | 33));
                if !sharing_conflict || started.elapsed() >= Duration::from_secs(2) {
                    return Err(error);
                }
                std::thread::sleep(Duration::from_millis(20));
            }
        }
    }
}

pub fn run(config: Config, action: Action, tx: Sender<Event>, cancel: Arc<AtomicBool>) {
    if action == Action::Estimate {
        let result = estimate(&config, &cancel, |text| {
            let _ = tx.send(Event::Log(text));
        });
        match result {
            Ok(estimate) => {
                let _ = tx.send(Event::Space {
                    used: 0,
                    remaining: estimate.recommended_free_bytes,
                    reclaimable: 0,
                });
                let _ = tx.send(Event::Log(format!(
                    "建议工作卷空闲 {:.1} GiB；依据: {}",
                    estimate.recommended_free_bytes as f64 / GIB as f64,
                    estimate.basis
                )));
                let _ = tx.send(Event::Log(serde_json::to_string_pretty(&estimate).unwrap_or_default()));
                let _ = tx.send(Event::Finished {
                    success: true,
                    message: "已按选定输入完成 Windows 原生空间估算；真实构建峰值将持续测量。".into(),
                });
            }
            Err(error) => {
                let _ = tx.send(Event::Finished {
                    success: false,
                    message: format!("空间估算失败: {error:#}"),
                });
            }
        }
        return;
    }
    if let Err(error) = run_job(config, action, tx.clone(), cancel) {
        let _ = tx.send(Event::Log(format!("错误: {error:#}")));
        let _ = tx.send(Event::Finished {
            success: false,
            message: format!("作业停止: {error:#}"),
        });
    }
}

fn validate_resources(config: &Config) -> Result<()> {
    if !(2048..=65536).contains(&config.memory_mb) || !(1..=64).contains(&config.cpus) {
        bail!("内存需2048–65536MiB，CPU需1–64");
    }
    if !["auto", "native", "whpx", "tcg"].contains(&config.accelerator.as_str()) {
        bail!("无效加速方式");
    }
    if let Some(date) = &config.security_patch_date {
        if parse_security_patch_date(date).is_none() {
            bail!("自定义安全补丁日期无效（需 YYYY-MM-DD 真实日历日期，如 2026-12-01）");
        }
    }
    Ok(())
}

fn try_create_ntfs_container(
    container: &Path,
    job_id: &str,
    out: &Path,
    required_bytes: u64,
    forbidden: &[&Path],
) -> Option<(PathBuf, PathBuf, bool)> {
    let Ok(plain_container) = package::plain_path(container) else {
        return None;
    };
    if forbidden.iter().any(|other| !separate(&plain_container, other)) {
        return None;
    }
    if !is_ntfs_volume(&plain_container) {
        return None;
    }
    let work_dir = plain_container.join("work");
    if fs::create_dir_all(&work_dir).is_err() {
        return None;
    }
    if !fs2::available_space(&work_dir).is_ok_and(|free| free >= required_bytes) {
        let _ = fs::remove_dir(&work_dir);
        let _ = fs::remove_dir(&plain_container);
        if let Some(parent) = plain_container.parent() {
            let _ = fs::remove_dir(parent);
        }
        return None;
    }
    let case_sensitive = enable_ntfs_case_sensitivity(&work_dir);
    let tmp_dir = plain_container.join("tmp");
    if fs::create_dir_all(&tmp_dir).is_err() {
        let _ = fs::remove_dir(&work_dir);
        let _ = fs::remove_dir(&plain_container);
        return None;
    }
    let marker = json!({
        "schema": 1,
        "owner": OWNER,
        "job_id": job_id,
        "backend": "windows-native",
        "case_sensitive": case_sensitive,
        "out": out.to_string_lossy(),
    });
    if serde_json::to_vec_pretty(&marker)
        .map_err(io::Error::other)
        .and_then(|bytes| fs::write(plain_container.join(".op13-work-owned.json"), bytes))
        .is_err()
    {
        let _ = fs::remove_dir(&tmp_dir);
        let _ = fs::remove_dir(&work_dir);
        let _ = fs::remove_dir(&plain_container);
        return None;
    }
    Some((work_dir, tmp_dir, case_sensitive))
}

fn prepare_native_workspace(
    state: &ContextState,
    cache: &Path,
    runtime_path: &Path,
    current_estimate: Option<&Estimate>,
    resume: bool,
    building: bool,
    config: &Config,
) -> Result<NativeWorkspace> {
    let out = &state.out;
    let job_id = state.job.lock().unwrap().job_id.clone();
    let runtime_dir = package::plain_path(&out.join("runtime")).context("验证运行状态目录")?;
    fs::create_dir_all(&runtime_dir).context("创建运行状态目录")?;
    let marker_path = runtime_dir.join(".op13-owned.json");

    if resume {
        let marker: Value = serde_json::from_reader(
            File::open(package::plain_path(&marker_path)?).context("保留现场缺归属记录 .op13-owned.json")?,
        )?;
        if marker["job_id"].as_str() != Some(job_id.as_str()) || marker["owner"].as_str() != Some(OWNER) {
            bail!("恢复工作目录不属于该作业或已清理");
        }
        if marker.get("backend").and_then(Value::as_str) != Some("windows-native") {
            bail!("该旧作业由早期虚拟机版本创建，请新建输出目录以使用 Windows 原生直通引擎");
        }
        let external = marker["external_ntfs_work"].as_bool().unwrap_or(false);
        let work_dir = match marker["work_dir"].as_str() {
            Some(s) => package::plain_path(Path::new(s))?,
            None => package::plain_path(&runtime_dir.join("work"))?,
        };
        if !work_dir.is_dir() {
            bail!("恢复工作目录不存在或已被移除: {}", work_dir.display());
        }
        if !is_ntfs_volume(&work_dir) {
            bail!("恢复工作目录不位于 NTFS 卷: {}", work_dir.display());
        }
        let _ = enable_ntfs_case_sensitivity(&work_dir);
        if external {
            let guest_ok = File::open(work_dir.join(".op13-guest-owned.json"))
                .ok()
                .and_then(|f| serde_json::from_reader::<_, Value>(f).ok())
                .is_some_and(|v| v["job_id"].as_str() == Some(job_id.as_str()));
            let container_ok = marker["work_container"]
                .as_str()
                .and_then(|c| File::open(Path::new(c).join(".op13-work-owned.json")).ok())
                .and_then(|f| serde_json::from_reader::<_, Value>(f).ok())
                .is_some_and(|v| v["owner"].as_str() == Some(OWNER) && v["job_id"].as_str() == Some(job_id.as_str()));
            if !guest_ok && !container_ok {
                bail!("外部 NTFS 工作目录缺少匹配本作业的归属凭据: {}", work_dir.display());
            }
        }
        let tmp_dir = match marker["tmp_dir"].as_str() {
            Some(s) => package::plain_path(Path::new(s))?,
            None if external => work_dir.parent().unwrap_or(&runtime_dir).join("tmp"),
            None => runtime_dir.join("tmp"),
        };
        fs::create_dir_all(&tmp_dir)?;
        verify_transfers(state)?;
        return Ok(NativeWorkspace {
            work_dir,
            tmp_dir,
            external_ntfs_work: external,
        });
    }

    if is_ntfs_volume(out) {
        let local_work = package::plain_path(&runtime_dir.join("work"))?;
        fs::create_dir_all(&local_work)?;
        let case_sensitive = enable_ntfs_case_sensitivity(&local_work);
        let free = fs2::available_space(out)?;
        let required = current_estimate.map_or(2 * GIB, |e| e.recommended_free_bytes);
        state.emit(Event::Space {
            used: 0,
            remaining: required,
            reclaimable: 0,
        });
        if free < required {
            let _ = fs::remove_dir(&local_work);
            bail!(
                "输出卷空闲 {:.1} GiB，按选定输入建议还需 {:.1} GiB；可更换输出卷",
                free as f64 / GIB as f64,
                required as f64 / GIB as f64
            );
        }
        let local_tmp = package::plain_path(&runtime_dir.join("tmp"))?;
        fs::create_dir_all(&local_tmp)?;
        fs::write(
            &marker_path,
            serde_json::to_vec_pretty(&json!({
                "owner": OWNER,
                "job_id": job_id,
                "backend": "windows-native",
                "work_dir": local_work.to_string_lossy(),
                "tmp_dir": local_tmp.to_string_lossy(),
                "case_sensitive": case_sensitive,
                "external_ntfs_work": false,
                "sparse_capacity_is_usage": false,
            }))?,
        )?;
        return Ok(NativeWorkspace {
            work_dir: local_work,
            tmp_dir: local_tmp,
            external_ntfs_work: false,
        });
    }

    // Output directory is on exFAT/FAT32: allocate an external NTFS work directory automatically.
    let out_free = fs2::available_space(out)?;
    let out_required = current_estimate.map_or(512 * 1024 * 1024, |e| e.exported_images_budget_bytes + GIB);
    if out_free < out_required {
        bail!(
            "输出卷空闲 {:.1} GiB，不足以存放最终导出的五分区镜像与日志（至少需 {:.1} GiB）",
            out_free as f64 / GIB as f64,
            out_required as f64 / GIB as f64
        );
    }
    let work_required = current_estimate.map_or(2 * GIB, |e| {
        e.recommended_free_bytes
            .saturating_sub(e.exported_images_budget_bytes)
            .max(16 * GIB)
    });
    state.emit(Event::Space {
        used: 0,
        remaining: work_required + out_required,
        reclaimable: 0,
    });

    let base_path = Path::new(&config.base);
    let donor_path = Path::new(&config.donor);
    let mut forbidden: Vec<&Path> = vec![out.as_path(), runtime_path];
    if building {
        forbidden.push(base_path);
        forbidden.push(donor_path);
    }

    let cache_container = cache.join("native-work").join(&job_id);
    let mut allocated = try_create_ntfs_container(&cache_container, &job_id, out, work_required, &forbidden)
        .map(|(work_dir, tmp_dir, cs)| (cache_container, work_dir, tmp_dir, cs));

    if allocated.is_none() {
        let mut forbidden_with_cache = forbidden.clone();
        forbidden_with_cache.push(cache);
        for (letter, _root, free) in fixed_drive_candidates() {
            if free < work_required {
                continue;
            }
            let drive_container = PathBuf::from(format!("{letter}:\\OP13-native-work\\{job_id}"));
            if let Some((work_dir, tmp_dir, cs)) =
                try_create_ntfs_container(&drive_container, &job_id, out, work_required, &forbidden_with_cache)
            {
                allocated = Some((drive_container, work_dir, tmp_dir, cs));
                break;
            }
        }
    }

    let Some((work_container, work_dir, tmp_dir, case_sensitive)) = allocated else {
        bail!(
            "输出目录所在卷（如 exFAT）不是 NTFS，且未找到空闲空间 >= {:.1} GiB 的本地 NTFS 卷用于 Android 分区构建",
            work_required as f64 / GIB as f64
        );
    };

    state.log(format!(
        "输出目录位于非 NTFS 卷（如 exFAT），已自动分配本地 NTFS 高速工作区: {}",
        work_dir.display()
    ));
    fs::write(
        &marker_path,
        serde_json::to_vec_pretty(&json!({
            "owner": OWNER,
            "job_id": job_id,
            "backend": "windows-native",
            "work_dir": work_dir.to_string_lossy(),
            "work_container": work_container.to_string_lossy(),
            "tmp_dir": tmp_dir.to_string_lossy(),
            "case_sensitive": case_sensitive,
            "external_ntfs_work": true,
            "sparse_capacity_is_usage": false,
        }))?,
    )?;
    Ok(NativeWorkspace {
        work_dir,
        tmp_dir,
        external_ntfs_work: true,
    })
}

fn run_job(mut config: Config, action: Action, tx: Sender<Event>, cancel: Arc<AtomicBool>) -> Result<()> {
    validate_resources(&config)?;
    let out = package::plain_path(Path::new(&config.out))?;
    let cache = package::plain_path(Path::new(&config.cache))?;
    if !separate(&out, &cache) {
        bail!("输出目录与共享运行环境缓存不能互相包含");
    }
    let resume = action == Action::Resume;
    let existing = if resume {
        let path = package::plain_path(&out.join("job.json"))?;
        let job: Job = serde_json::from_reader(File::open(path).context("继续构建需已有 job.json")?)?;
        if job.owner != OWNER || job.schema != 1 {
            bail!("输出目录不属于本工具，拒绝恢复");
        }
        if job.status == "completed" {
            bail!("作业已完成，IMG与日志已交付");
        }
        for (requested, original) in [(&config.base, &job.config.base), (&config.donor, &job.config.donor)] {
            if !requested.is_empty() && absolute_directory(requested)? != absolute_directory(original)? {
                bail!("恢复不能更换两份输入，请建新的输出目录");
            }
        }
        if config.security_patch_date.is_some() && config.security_patch_date != job.config.security_patch_date {
            bail!("恢复不能更换安全补丁日期模式或目标日期，请建新的输出目录");
        }
        config.base = job.config.base.clone();
        config.donor = job.config.donor.clone();
        config.security_patch_date = job.config.security_patch_date.clone();
        Some(job)
    } else {
        if out.exists() && fs::read_dir(&out)?.next().is_some() {
            bail!("输出目录必须新建或为空，已有作业请使用继续构建");
        }
        None
    };
    let building = existing.as_ref().map_or(action == Action::Build, |job| job.action == "build");
    if building {
        let (base, donor) = validate_inputs(&config)?;
        if !separate(&out, &base) || !separate(&out, &donor) || !separate(&cache, &base) || !separate(&cache, &donor) {
            bail!("输入、输出和运行环境缓存必须互相独立");
        }
        config.base = base.to_string_lossy().into_owned();
        config.donor = donor.to_string_lossy().into_owned();
    }
    fs::create_dir_all(&out)?;
    let lock_path = package::plain_path(&out.join(".op13-job.lock"))?;
    let job_lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(lock_path)?;
    job_lock.try_lock_exclusive().context("该作业已有另一进程运行，请等待完成")?;
    let log_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(package::plain_path(&out.join("terminal.log"))?)?;
    let mut random = [0u8; 24];
    rand::rng().fill_bytes(&mut random);
    let job_id = format!("op13-{}-{}", now(), hex(&random[..6]));
    let job = existing.unwrap_or_else(|| Job {
        schema: 1,
        owner: OWNER.into(),
        job_id,
        runtime_build_id: String::new(),
        pending_runtime_build_id: None,
        resume_constraints: Value::Null,
        status: "starting".into(),
        action: if building { "build" } else { "diagnose" }.into(),
        config: config.clone(),
        created_at: now(),
        updated_at: now(),
        transfers: BTreeMap::new(),
        next_export: 0,
        input_requests: 0,
        imported_bytes: 0,
        imported_complete: false,
        guest_ready: false,
        guest_finished: None,
        peak_host_allocated_bytes: 0,
        peak_host_logical_bytes: 0,
        peak_guest_work_bytes: 0,
        accelerator: Some("windows-native".into()),
        attempts: Vec::new(),
        estimate: None,
        errors: Vec::new(),
        cleanup: None,
        last_guest_space: None,
        security_patch: None,
    });
    let state = ContextState {
        out: out.clone(),
        job: Arc::new(Mutex::new(job)),
        tx,
        log: Arc::new(Mutex::new(log_file)),
        events_log: Arc::new(Mutex::new(None)),
        cancel,
        server_stop: Arc::new(AtomicBool::new(false)),
        in_flight: Arc::new(Mutex::new(HashSet::new())),
        host_failure: Arc::new(Mutex::new(None)),
        work_sample_cache: Arc::new(Mutex::new((None, Usage::default()))),
    };
    state.log(format!(
        "Rust Windows 原生引擎 v{} · {} · {}",
        env!("CARGO_PKG_VERSION"),
        if resume {
            "继续作业"
        } else if building {
            "完整构建"
        } else {
            "环境诊断"
        },
        out.display()
    ));
    state.save()?;
    let outcome = (|| -> Result<()> {
        state.emit(Event::Phase("runtime".into()));
        let runtime = package::ensure_runtime_cancellable(&cache, &state.cancel, |text| state.log(text))?;
        if !separate(&out, &runtime) {
            bail!("输出目录不能与运行环境重叠");
        }
        let manifest: Value = serde_json::from_reader(File::open(runtime.join("manifest.json"))?)?;
        let build_id = manifest["build_id"].as_str().unwrap_or("development-runtime").to_string();
        if let Some(backend) = manifest.get("backend").and_then(Value::as_str) {
            if backend != "windows-native" {
                bail!("运行环境后端为 {backend}，当前宿主仅支持 windows-native 原生直通运行环境");
            }
        }
        if building && manifest["guest_integrated"] != true {
            bail!("内置运行环境尚未集成当前 guest，不能构建 ROM");
        }
        for rel in NATIVE_REQUIRED_FILES {
            let tool_path = runtime.join(rel);
            package::plain_path(&tool_path).with_context(|| format!("验证内置原生组件 {}", tool_path.display()))?;
            if !tool_path.is_file() {
                bail!("缺内置原生运行组件: {}", tool_path.display());
            }
        }
        let previous_build_id = state.job.lock().unwrap().runtime_build_id.clone();
        if let Some(pending) = state.job.lock().unwrap().pending_runtime_build_id.as_ref() {
            if pending != &build_id {
                bail!("待恢复运行环境为 {pending}，请使用对应版本继续该作业");
            }
        }
        if resume && !previous_build_id.is_empty() && previous_build_id != build_id {
            let compatible = manifest["resume_compatible_builds"]
                .as_array()
                .is_some_and(|builds| builds.iter().any(|id| id.as_str() == Some(previous_build_id.as_str())));
            if !compatible {
                bail!("运行环境版本变化，请使用原 EXE 完成已有作业");
            }
            verify_upgrade_stages(&state, &manifest)?;
            let mut job = state.job.lock().unwrap();
            job.pending_runtime_build_id = Some(build_id.clone());
            job.resume_constraints = json!({
                "schema": 1,
                "from_build_id": previous_build_id,
                "to_build_id": build_id.clone(),
                "phase_order": manifest["phases"],
                "unstarted_stages": manifest.get("resume_requires_unstarted_stages").cloned().unwrap_or(json!([])),
                "unfinished_stages": manifest.get("resume_requires_unfinished_stages").cloned().unwrap_or(json!([])),
                "basis": manifest["resume_compatibility_basis"]
            });
        }
        {
            let mut job = state.job.lock().unwrap();
            if job.pending_runtime_build_id.is_none() {
                job.runtime_build_id = build_id;
            }
            job.config = config.clone();
            job.guest_ready = false;
            job.guest_finished = None;
            job.status = "preflight".into();
        }
        state.save()?;
        if resume {
            let previous = {
                let job = state.job.lock().unwrap();
                job.security_patch
                    .as_ref()
                    .and_then(|v| patch_report_for(v, job.config.security_patch_date.as_deref()))
            };
            if let Some(report) = previous {
                state.emit(Event::SecurityPatch(report));
            }
        }
        let current_estimate = if building {
            state.emit(Event::Phase("estimate".into()));
            Some(estimate(&config, &state.cancel, |text| state.log(text))?)
        } else {
            None
        };
        if let Some(estimate) = &current_estimate {
            if resume {
                let job = state.job.lock().unwrap();
                if let Some(previous) = &job.estimate {
                    if serde_json::to_value(&previous.inputs)? != serde_json::to_value(&estimate.inputs)? {
                        bail!("输入大小/文件数/最新修改时间变化，拒绝在旧工程继续；请建新作业");
                    }
                }
            }
            state.job.lock().unwrap().estimate = Some(estimate.clone());
            fs::write(
                package::plain_path(&out.join("space-estimate.json"))?,
                serde_json::to_vec_pretty(estimate)?,
            )?;
            state.log(format!(
                "暂存分区 {:.2} GiB，目标五分区 {:.2} GiB，建议空闲 {:.1} GiB",
                estimate.import_logical_bytes as f64 / GIB as f64,
                estimate.target_logical_bytes as f64 / GIB as f64,
                estimate.recommended_free_bytes as f64 / GIB as f64
            ));
            state.log(format!("空间依据: {}", estimate.basis));
        }

        let workspace = prepare_native_workspace(
            &state,
            &cache,
            &runtime,
            current_estimate.as_ref(),
            resume,
            building,
            &config,
        )?;
        state.save()?;

        rand::rng().fill_bytes(&mut random);
        let token = hex(&random);
        let server = Server::http_with_io_timeout(("127.0.0.1", 0), Duration::from_secs(30))
            .map_err(|error| anyhow::anyhow!("创建本机桥接失败: {error}"))?;
        let port = server.server_addr().to_ip().context("本机桥接地址无效")?.port();
        let server_state = state.clone();
        let server_token = token.clone();
        let server_thread = std::thread::spawn(move || serve(server, server_state, server_token, resume));
        let run_result = run_native(&state, &config, &runtime, &workspace, building, port, &token);
        state.server_stop.store(true, Ordering::SeqCst);
        if server_thread.join().is_err() {
            state.mark_failure("本机桥接线程异常退出");
        }
        state.flush_events();
        run_result?;
        state.check_host()?;
        let job = state.job.lock().unwrap().clone();
        if job.guest_finished.as_deref() != Some("completed") {
            bail!(
                "{}；保留工作现场，可从 job.json 继续",
                if job.guest_finished.as_deref() == Some("cancelled") {
                    "作业已取消"
                } else {
                    "补丁或诊断失败"
                }
            );
        }
        if !state.in_flight.lock().unwrap().is_empty() {
            bail!("输出传输尚未完成，保留工作现场");
        }
        if building {
            complete_images(&out, &job)?;
        }
        {
            let mut job = state.job.lock().unwrap();
            job.status = "completed".into();
        }
        state.save()?;
        cleanup_owned(&state, config.keep_work)?;
        state.log(format!(
            "{} · {}",
            if building {
                "五个 IMG 已通过 Windows 原生直通生成并完整校验"
            } else {
                "Windows 原生离线环境诊断已通过"
            },
            out.display()
        ));
        Ok(())
    })();
    if let Err(error) = &outcome {
        let status = if state.job.lock().unwrap().guest_finished.as_deref() == Some("cancelled")
            || state.cancel.load(Ordering::SeqCst)
        {
            "cancelled"
        } else {
            "failed"
        };
        state.job.lock().unwrap().status = status.into();
        state.error(format!("{error:#}"));
        let _ = state.save();
    }
    let success = outcome.is_ok();
    let message = if success {
        format!(
            "{}，输出位于 {}",
            if building { "五分区 IMG 构建完成" } else { "离线环境诊断完成" },
            out.display()
        )
    } else {
        format!(
            "作业{}，日志与可恢复现场位于 {}",
            if state.cancel.load(Ordering::SeqCst) { "已取消" } else { "失败" },
            out.display()
        )
    };
    state.emit(Event::Finished { success, message });
    FileExt::unlock(&job_lock)?;
    Ok(())
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|value| format!("{value:02x}")).collect()
}

fn verify_transfers(state: &ContextState) -> Result<()> {
    let transfers = state.job.lock().unwrap().transfers.clone();
    for (name, size) in transfers {
        if fixed_output(&name) {
            let path = package::plain_path(&state.out.join(&name))?;
            if !path.is_file() || fs::metadata(&path)?.len() != size {
                bail!("恢复所需已完成输出丢失或长度变动: {name}");
            }
            state.emit(Event::Artifact {
                path: path.to_string_lossy().into_owned(),
                bytes: size,
            });
        }
    }
    Ok(())
}

fn verify_upgrade_stages(state: &ContextState, manifest: &Value) -> Result<()> {
    let mut requirements = Vec::new();
    for key in ["resume_requires_unstarted_stages", "resume_requires_unfinished_stages"] {
        if let Some(values) = manifest.get(key) {
            let values = values.as_array().context("运行环境恢复阶段约束必须是数组")?;
            for value in values {
                let stage = value.as_str().context("运行环境恢复阶段名称必须是字符串")?;
                let phase = stage
                    .strip_prefix("patch:")
                    .filter(|phase| !phase.is_empty())
                    .context("运行环境恢复约束只能指定非空 patch 阶段")?;
                requirements.push((stage.to_string(), phase.to_string(), key == "resume_requires_unfinished_stages"));
            }
        }
    }
    if requirements.is_empty() {
        return Ok(());
    }
    let job = state.job.lock().unwrap().clone();
    if job.action != "build" {
        return Ok(());
    }
    let ledger = File::open(package::plain_path(&state.out.join("export-paths.jsonl"))?)
        .context("跨版本恢复缺少已确认的 guest 状态导出清单")?;
    if ledger.metadata()?.len() > 64 * 1024 * 1024 {
        bail!("guest 状态导出清单过大，无法安全验证恢复阶段");
    }
    let mut latest = None;
    for line in BufReader::new(ledger).lines() {
        let line = line?;
        if line.len() > 128 * 1024 {
            bail!("guest 状态导出清单条目过大");
        }
        let row: Value = serde_json::from_str(&line).context("guest 状态导出清单格式无效")?;
        if row["original_path"] == "records/guest-state.json" && row["status"] == "completed" {
            latest = Some(row);
        }
    }
    let row = latest.context("跨版本恢复缺少已完成传输的 guest 状态")?;
    let stored = row["stored_path"].as_str().context("guest 状态导出缺少存储路径")?;
    validate_output(stored)?;
    if !stored.starts_with("records/files/") {
        bail!("guest 状态存储路径不属于诊断记录目录");
    }
    let bytes = row["bytes"].as_u64().context("guest 状态导出缺少有效文件长度")?;
    if bytes == 0 || bytes > 16 * 1024 * 1024 || job.transfers.get(stored) != Some(&bytes) {
        bail!("guest 状态长度无效或传输未确认");
    }
    let file = File::open(package::plain_path(&state.out.join(stored))?)?;
    if file.metadata()?.len() != bytes {
        bail!("已导出的 guest 状态长度发生变化");
    }
    let guest: Value = serde_json::from_reader(file)?;
    if guest["schema"] != 2 || guest["job_id"] != job.job_id || guest["action"] != "build" {
        bail!("已导出的 guest 状态版本、作业编号或操作类型不匹配");
    }
    let stages = guest["stages"].as_object().context("guest 状态缺少有效阶段记录")?;
    let phases = guest["phase_order"].as_array().context("guest 状态缺少有效阶段顺序")?;
    if requirements.iter().any(|(_, _, unfinished)| *unfinished) {
        let current = manifest["phases"].as_array().context("新运行环境清单缺少有效阶段顺序")?;
        if phases != current {
            bail!("新旧运行环境阶段顺序不一致，无法从未完成阶段跨版本恢复");
        }
    }
    let mut seen = HashSet::new();
    let phases: Vec<&str> = phases
        .iter()
        .map(|value| {
            let phase = value
                .as_str()
                .filter(|phase| !phase.is_empty())
                .context("guest 状态阶段名称无效")?;
            if !seen.insert(phase) {
                bail!("guest 状态阶段顺序含重复名称");
            }
            Ok(phase)
        })
        .collect::<Result<_>>()?;
    for (stage, phase, unfinished) in requirements {
        let position = phases
            .iter()
            .position(|value| *value == phase)
            .context(format!("guest 状态阶段顺序缺少恢复约束阶段: {stage}"))?;
        if !unfinished {
            if stages.contains_key(&stage) {
                bail!("跨版本恢复要求 {stage} 尚未开始，但保留现场已记录该阶段");
            }
            continue;
        }
        if let Some(value) = stages.get(&stage) {
            if !matches!(value["status"].as_str(), Some("failed" | "cancelled" | "interrupted")) {
                bail!("跨版本恢复要求 {stage} 未完成且已停止，但保留现场状态不满足要求");
            }
        }
        for (started, value) in stages {
            if started.starts_with("pack:") {
                bail!("保留现场已开始 {started}，无法跨版本重跑前序补丁");
            }
            if let Some(started_phase) = started.strip_prefix("patch:") {
                let started_position = phases
                    .iter()
                    .position(|phase| *phase == started_phase)
                    .context(format!("保留现场含阶段顺序之外的补丁: {started}"))?;
                if started_position > position {
                    bail!("保留现场已开始 {stage} 之后的 {started}，无法跨版本恢复");
                }
            }
            if value["status"].as_str() == Some("running") {
                bail!("保留现场阶段 {started} 仍在运行，无法安全跨版本恢复");
            }
        }
    }
    Ok(())
}

fn complete_images(out: &Path, job: &Job) -> Result<()> {
    for part in IMAGE_PARTS {
        let name = format!("out/images/{part}.img");
        let size = job.transfers.get(&name).context(format!("缺完成传输: {part}.img"))?;
        let path = package::plain_path(&out.join(name))?;
        if *size == 0 || !path.is_file() || fs::metadata(path)?.len() != *size {
            bail!("IMG未完整导出: {part}");
        }
    }
    Ok(())
}

#[cfg(windows)]
struct WinJobObject(windows_sys::Win32::Foundation::HANDLE);

#[cfg(windows)]
unsafe impl Send for WinJobObject {}

#[cfg(windows)]
impl WinJobObject {
    fn create_kill_on_close() -> Result<Self> {
        use windows_sys::Win32::System::JobObjects::{
            CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        };
        unsafe {
            let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if handle.is_null() {
                return Err(io::Error::last_os_error()).context("创建 Win32 Job Object 失败");
            }
            let job = Self(handle);
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = SetInformationJobObject(
                job.0,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const core::ffi::c_void,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if ok == 0 {
                return Err(io::Error::last_os_error()).context("配置 Win32 Job Object 失败");
            }
            Ok(job)
        }
    }

    fn assign(&self, child: &std::process::Child) -> Result<()> {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::System::JobObjects::AssignProcessToJobObject;
        let ok = unsafe { AssignProcessToJobObject(self.0, child.as_raw_handle() as _) };
        if ok == 0 {
            return Err(io::Error::last_os_error()).context("绑定子进程至 Win32 Job Object 失败");
        }
        Ok(())
    }

    fn terminate(&self, exit_code: u32) {
        use windows_sys::Win32::System::JobObjects::TerminateJobObject;
        unsafe {
            let _ = TerminateJobObject(self.0, exit_code);
        }
    }
}

#[cfg(windows)]
impl Drop for WinJobObject {
    fn drop(&mut self) {
        use windows_sys::Win32::Foundation::CloseHandle;
        use windows_sys::Win32::System::JobObjects::TerminateJobObject;
        unsafe {
            let _ = TerminateJobObject(self.0, 1);
            let _ = CloseHandle(self.0);
        }
    }
}

struct OwnedJobChild {
    child: std::process::Child,
    #[cfg(windows)]
    job: WinJobObject,
}

impl OwnedJobChild {
    fn spawn(mut command: Command) -> Result<Self> {
        #[cfg(windows)]
        {
            let job = WinJobObject::create_kill_on_close()?;
            let mut child = command.spawn().context("无法启动内置 Python 原生 worker")?;
            if let Err(err) = job.assign(&child) {
                let _ = child.kill();
                let _ = child.wait();
                return Err(err);
            }
            Ok(Self { child, job })
        }
        #[cfg(not(windows))]
        {
            let child = command.spawn().context("无法启动内置 Python 原生 worker")?;
            Ok(Self { child })
        }
    }

    fn try_wait(&mut self) -> io::Result<Option<std::process::ExitStatus>> {
        self.child.try_wait()
    }

    fn kill_tree(&mut self) -> io::Result<std::process::ExitStatus> {
        #[cfg(windows)]
        self.job.terminate(1);
        let _ = self.child.kill();
        self.child.wait()
    }

    fn terminate_remaining(&self) {
        #[cfg(windows)]
        self.job.terminate(1);
    }
}

impl Drop for OwnedJobChild {
    fn drop(&mut self) {
        #[cfg(windows)]
        self.job.terminate(1);
        if !matches!(self.child.try_wait(), Ok(Some(_))) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }
}

fn configure_native_environment(command: &mut Command, runtime: &Path, workspace: &NativeWorkspace, config: &Config) {
    command.env_clear();
    let sys_root = std::env::var("SYSTEMROOT").unwrap_or_else(|_| r"C:\Windows".to_string());
    let win_dir = std::env::var("WINDIR").unwrap_or_else(|_| sys_root.clone());
    let comspec = std::env::var("COMSPEC").unwrap_or_else(|_| format!(r"{sys_root}\System32\cmd.exe"));
    let pathext = std::env::var("PATHEXT").unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".to_string());
    command.env("SYSTEMROOT", &sys_root);
    command.env("WINDIR", &win_dir);
    command.env("COMSPEC", &comspec);
    command.env("PATHEXT", &pathext);
    if let Ok(drive) = std::env::var("SYSTEMDRIVE") {
        command.env("SYSTEMDRIVE", drive);
    } else {
        command.env("SYSTEMDRIVE", "C:");
    }
    for passthrough in [
        "USERNAME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
    ] {
        if let Some(val) = std::env::var_os(passthrough) {
            command.env(passthrough, val);
        }
    }

    // Strict isolated PATH: bundled tools + MSYS2 usr/bin + System32; NEVER WindowsApps (WSL).
    let strict_path = [
        runtime.join(r"tools\bin"),
        runtime.join(r"tools\e2fs"),
        runtime.join(r"tools\erofs"),
        runtime.join(r"tools\jdk\bin"),
        runtime.join(r"tools\python"),
        runtime.join(r"tools\python\Scripts"),
        runtime.join(r"usr\bin"),
        PathBuf::from(&sys_root).join("System32"),
        PathBuf::from(&sys_root),
    ]
    .into_iter()
    .map(|p| p.to_string_lossy().into_owned())
    .collect::<Vec<_>>()
    .join(";");

    let policy_heap_mb = (config.memory_mb / 2).clamp(768, 4096);
    let ndk_root = runtime.join(r"tools\android-ndk-r25c");

    let tmp_posix = workspace.tmp_dir.to_string_lossy().replace('\\', "/");
    command.env("PATH", strict_path);
    command.env("TEMP", &workspace.tmp_dir);
    command.env("TMP", &workspace.tmp_dir);
    command.env("TMPDIR", &tmp_posix);
    command.env("OP13_BACKEND", "windows-native");
    command.env("OP13_RUNTIME_ROOT", runtime);
    command.env("OP13_CPUS", config.cpus.to_string());
    command.env("OP13_POLICY_HEAP", format!("{policy_heap_mb}m"));
    command.env("JAVA_HOME", runtime.join(r"tools\jdk"));
    command.env("ANDROID_NDK_HOME", &ndk_root);
    command.env("NDK_HOME", &ndk_root);
    command.env("MSYS", "winsymlinks:sys disable_pcon");
    command.env("MSYS2_ARG_CONV_EXCL", "*");
    command.env("OPENSSL_CONF", runtime.join(r"usr\ssl\openssl.cnf"));
    command.env("PYTHONUTF8", "1");
    command.env("PYTHONDONTWRITEBYTECODE", "1");
    command.env("LANG", "C.UTF-8");
    command.env("LC_ALL", "C.UTF-8");
}

fn run_native(
    state: &ContextState,
    config: &Config,
    runtime: &Path,
    workspace: &NativeWorkspace,
    building: bool,
    port: u16,
    token: &str,
) -> Result<()> {
    if state.cancel.load(Ordering::SeqCst) {
        bail!("启动前已取消");
    }
    if matches!(config.accelerator.as_str(), "whpx" | "tcg") {
        state.log(format!(
            "提示: 已忽略旧版虚拟机参数 --accelerator {}，直接使用 Windows 原生直通引擎。",
            config.accelerator
        ));
    }

    let python_exe = runtime.join("tools/python/python.exe");
    let mut args = vec![
        "-u".to_string(),
        "-B".to_string(),
        runtime.join("guest/guest.py").to_string_lossy().into_owned(),
        "--backend".to_string(),
        "windows-native".to_string(),
        "--server".to_string(),
        format!("http://127.0.0.1:{port}"),
        "--token".to_string(),
        token.to_string(),
        "--work".to_string(),
        workspace.work_dir.to_string_lossy().into_owned(),
        "--port".to_string(),
        runtime.join("port").to_string_lossy().into_owned(),
        "--host-out".to_string(),
        state.out.to_string_lossy().into_owned(),
    ];
    if building {
        args.push("--base".to_string());
        args.push(config.base.clone());
        args.push("--donor".to_string());
        args.push(config.donor.clone());
    }

    let log_path = package::plain_path(&state.out.join("native-worker.log"))?;
    let worker_log = OpenOptions::new().create(true).append(true).open(&log_path)?;
    let offset = worker_log.metadata()?.len();

    let mut command = hidden_command(&python_exe);
    configure_native_environment(&mut command, runtime, workspace, config);
    command
        .current_dir(&workspace.work_dir)
        .args(&args)
        .stdin(Stdio::null())
        .stdout(Stdio::from(worker_log.try_clone()?))
        .stderr(Stdio::from(worker_log));

    let policy_heap_mb = (config.memory_mb / 2).clamp(768, 4096);
    state.log(format!(
        "启动 Windows 原生直通引擎 (windows-native) · 策略堆 {} MiB / {} CPU{}",
        policy_heap_mb,
        config.cpus,
        if workspace.external_ntfs_work { " · 外部 NTFS 工作区" } else { "" }
    ));
    {
        let mut job = state.job.lock().unwrap();
        job.status = "running".into();
        job.accelerator = Some("windows-native".into());
    }
    state.save()?;

    let mut child = OwnedJobChild::spawn(command)?;
    let started = Instant::now();
    let mut sampled = Instant::now();
    let mut cancel_at = None;
    let mut finished_at = None;
    let mut failure = None;

    let exit_status = loop {
        if let Some(exit) = child.try_wait()? {
            break exit;
        }
        if let Err(error) = state.check_host() {
            failure = Some(format!("{error:#}"));
            break child.kill_tree()?;
        }
        let job = state.job.lock().unwrap().clone();
        if job.guest_finished.is_some() && finished_at.is_none() {
            finished_at = Some(Instant::now());
        }
        if state.cancel.load(Ordering::SeqCst) && cancel_at.is_none() {
            cancel_at = Some(Instant::now());
            state.log("已请求取消，等待 Windows 原生引擎保存当前阶段并导出诊断记录。");
        }
        if let Some(cancelled) = cancel_at {
            if cancelled.elapsed() > Duration::from_secs(90) {
                failure = Some("取消收尾超时，已终止本作业原生进程树；保留工作现场供恢复".to_string());
                break child.kill_tree()?;
            }
        }
        if let Some(finished) = finished_at {
            if finished.elapsed() > Duration::from_secs(45) {
                failure = Some("原生 worker 汇报结束后未正常退出，已回收进程树并保留工作现场".into());
                break child.kill_tree()?;
            }
        }
        if !job.guest_ready && started.elapsed() > Duration::from_secs(120) {
            let tail = console_tail(&log_path, offset)?;
            failure = Some(format!("原生引擎启动超过120秒未就绪: {tail}"));
            break child.kill_tree()?;
        }
        if sampled.elapsed() > Duration::from_secs(2) {
            sample_space(state)?;
            state.save()?;
            sampled = Instant::now();
        }
        std::thread::sleep(Duration::from_millis(200));
    };

    // Ensure every grandchild process (java/bash/clang++/mkfs.erofs) is terminated before cleanup/unlock.
    child.terminate_remaining();
    sample_space(state)?;

    let (ready, guest_finished) = {
        let job = state.job.lock().unwrap();
        (job.guest_ready, job.guest_finished.clone())
    };
    let sanitized: Vec<String> = args.iter().map(|v| v.replace(token, "<session-token>")).collect();
    state.job.lock().unwrap().attempts.push(json!({
        "backend": "windows-native",
        "accelerator": "windows-native",
        "exit_code": exit_status.code(),
        "seconds": started.elapsed().as_secs_f64(),
        "guest_ready": ready,
        "command": sanitized,
        "failure": failure,
    }));
    state.save()?;

    if let Some(failure) = failure {
        bail!("{failure}");
    }
    if !ready {
        bail!(
            "原生引擎在准备完成前退出 ({:?}): {}",
            exit_status.code(),
            console_tail(&log_path, offset)?
        );
    }
    if guest_finished.is_none() && !exit_status.success() {
        bail!(
            "原生引擎异常退出 ({:?}): {}",
            exit_status.code(),
            console_tail(&log_path, offset)?
        );
    }
    if guest_finished.as_deref() == Some("completed") && !exit_status.success() {
        bail!(
            "原生引擎汇报完成后异常退出 ({:?}): {}",
            exit_status.code(),
            console_tail(&log_path, offset)?
        );
    }
    Ok(())
}

fn console_tail(path: &Path, start: u64) -> Result<String> {
    use std::io::{Seek, SeekFrom};
    let mut file = File::open(path)?;
    let length = file.metadata()?.len();
    file.seek(SeekFrom::Start(length.saturating_sub(8192).max(start)))?;
    let mut output = Vec::new();
    file.read_to_end(&mut output)?;
    Ok(String::from_utf8_lossy(&output).into_owned())
}

fn read_owned_work_paths(out: &Path) -> (Option<PathBuf>, bool) {
    let marker_path = out.join("runtime/.op13-owned.json");
    let Ok(file) = File::open(marker_path) else {
        return (None, false);
    };
    let Ok(marker) = serde_json::from_reader::<_, Value>(file) else {
        return (None, false);
    };
    let external = marker["external_ntfs_work"].as_bool().unwrap_or(false);
    let work = marker["work_dir"].as_str().map(PathBuf::from).or_else(|| {
        let default_work = out.join("runtime/work");
        default_work.is_dir().then_some(default_work)
    });
    (work, external)
}

fn sample_space(state: &ContextState) -> Result<()> {
    // Scan top-level output entries excluding runtime/work (which may hold 80,000+ active files).
    let local_runtime_work = state.out.join("runtime/work");
    let mut roots_to_scan = Vec::new();
    if let Ok(entries) = fs::read_dir(&state.out) {
        for entry in entries.flatten() {
            let path = entry.path();
            if entry.file_name().to_string_lossy() == "runtime" {
                if let Ok(rt_entries) = fs::read_dir(&path) {
                    for rt_entry in rt_entries.flatten() {
                        let rt_path = rt_entry.path();
                        if rt_path != local_runtime_work {
                            roots_to_scan.push(rt_path);
                        }
                    }
                }
            } else {
                roots_to_scan.push(path);
            }
        }
    }
    let out_usage = scan_paths(roots_to_scan, &AtomicBool::new(false), true)?;

    let (work_dir_opt, _external) = read_owned_work_paths(&state.out);
    let work_usage = if let Some(work_dir) = work_dir_opt {
        let mut cache = state.work_sample_cache.lock().unwrap();
        if cache.0.is_none_or(|t| t.elapsed() >= Duration::from_secs(10)) {
            let measured = scan_work_dir_fast(&work_dir);
            *cache = (Some(Instant::now()), measured.clone());
            measured
        } else {
            cache.1.clone()
        }
    } else {
        Usage::default()
    };

    let disk = state.out.join("runtime/work.qcow2");
    let qcow_allocated = if disk.is_file() {
        allocated_size(&disk, fs::metadata(&disk)?.len()).unwrap_or(0)
    } else {
        0
    };

    let total_logical = out_usage.logical_bytes + work_usage.logical_bytes;
    let total_allocated = out_usage.allocated_bytes + work_usage.allocated_bytes;
    let work_allocated = work_usage.allocated_bytes + qcow_allocated;

    let (remaining, reclaimable, phase) = {
        let mut job = state.job.lock().unwrap();
        job.peak_host_allocated_bytes = job.peak_host_allocated_bytes.max(total_allocated);
        job.peak_host_logical_bytes = job.peak_host_logical_bytes.max(total_logical);
        let remaining = job
            .estimate
            .as_ref()
            .map_or(0, |estimate| estimate.recommended_free_bytes.saturating_sub(total_allocated));
        let guest_reclaimable = job
            .last_guest_space
            .as_ref()
            .and_then(|v| v["reclaimable_bytes"].as_u64())
            .unwrap_or(work_usage.allocated_bytes);
        let phase = job
            .last_guest_space
            .as_ref()
            .and_then(|v| v["stage"].as_str())
            .unwrap_or("runtime")
            .to_string();
        (remaining, guest_reclaimable.min(work_allocated), phase)
    };
    let record = json!({
        "time": now(),
        "phase": phase,
        "backend": "windows-native",
        "host_logical_bytes": total_logical,
        "host_allocated_bytes": total_allocated,
        "work_logical_bytes": work_usage.logical_bytes,
        "work_allocated_bytes": work_allocated,
        "allocation_method": "FILE_STANDARD_INFO.AllocationSize + WIN32_FIND_DATAW cluster rounding",
        "free_bytes": fs2::available_space(&state.out)?,
        "sparse_capacity_is_usage": false,
    });
    let mut output = OpenOptions::new()
        .create(true)
        .append(true)
        .open(package::plain_path(&state.out.join("space-host.jsonl"))?)?;
    serde_json::to_writer(&mut output, &record)?;
    output.write_all(b"\n")?;
    state.emit(Event::Space {
        used: total_allocated,
        remaining,
        reclaimable,
    });
    Ok(())
}

fn serve(server: Server, state: ContextState, token: String, resume: bool) {
    let mut workers: Vec<std::thread::JoinHandle<()>> = Vec::new();
    while !state.server_stop.load(Ordering::SeqCst) {
        match server.recv_timeout(Duration::from_millis(250)) {
            Ok(Some(request)) => {
                let mut index = 0;
                while index < workers.len() {
                    if workers[index].is_finished() {
                        if workers.swap_remove(index).join().is_err() {
                            state.mark_failure("本机桥接请求线程异常退出");
                        }
                    } else {
                        index += 1;
                    }
                }
                let context = state.clone();
                let secret = token.clone();
                workers.push(std::thread::spawn(move || {
                    if let Err(error) = handle_request(request, &context, &secret, resume) {
                        let message = format!("本机输入/输出桥接: {error:#}");
                        if !context.cancel.load(Ordering::SeqCst) && !context.server_stop.load(Ordering::SeqCst) {
                            context.mark_failure(message.clone());
                        }
                        context.error(message);
                    }
                }));
            }
            Ok(None) => {}
            Err(error) => {
                let message = format!("本机桥接服务失败: {error}");
                state.mark_failure(message.clone());
                state.error(message);
                break;
            }
        }
    }
    for worker in workers {
        if worker.join().is_err() {
            state.mark_failure("本机桥接请求线程异常退出");
        }
    }
}

fn respond_json(request: Request, value: Value) -> Result<()> {
    let header =
        Header::from_bytes("Content-Type", "application/json; charset=utf-8").map_err(|_| anyhow::anyhow!("HTTP头无效"))?;
    request.respond(Response::from_data(serde_json::to_vec(&value)?).with_header(header))?;
    Ok(())
}

fn accept_guest_ready(state: &ContextState, event: &Value) -> Result<()> {
    let mut job = state.job.lock().unwrap();
    if let Some(target) = job.pending_runtime_build_id.clone() {
        if event["runtime_build_id"].as_str() != Some(target.as_str()) || event["resume_constraints_validated"] != true {
            bail!("新运行环境尚未验证保留盘阶段；旧运行版本和恢复约束保留");
        }
        let previous = job.runtime_build_id.clone();
        let constraints = job.resume_constraints.clone();
        if constraints["schema"] != 1 || constraints["from_build_id"] != previous || constraints["to_build_id"] != target {
            bail!("待确认运行版本与恢复约束不一致");
        }
        job.attempts.push(json!({
            "kind": "runtime_compatibility_upgrade",
            "from": previous,
            "to": target.clone(),
            "basis": constraints["basis"],
            "guest_constraints_validated": true,
        }));
        job.runtime_build_id = target;
        job.pending_runtime_build_id = None;
        job.resume_constraints = Value::Null;
    }
    job.guest_ready = true;
    Ok(())
}

pub fn days_in_month(year: u32, month: u32) -> u32 {
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => 0,
    }
}

pub fn parse_security_patch_date(s: &str) -> Option<(u32, u32, u32)> {
    let b = s.as_bytes();
    if b.len() != 10
        || b[4] != b'-'
        || b[7] != b'-'
        || b.iter().enumerate().any(|(i, c)| i != 4 && i != 7 && !c.is_ascii_digit())
    {
        return None;
    }
    let year: u32 = s[0..4].parse().ok()?;
    let month: u32 = s[5..7].parse().ok()?;
    let day: u32 = s[8..10].parse().ok()?;
    let maximum = days_in_month(year, month);
    (year != 0 && day > 0 && day <= maximum).then_some((year, month, day))
}

pub fn preview_source_patch_dates(base: &str, donor: &str) -> [Option<String>; 3] {
    fn scan_prop(root: &str, candidates: &[&str], keys: &[&str]) -> Option<String> {
        let trimmed = root.trim();
        if trimmed.is_empty() {
            return None;
        }
        let root_path = Path::new(trimmed);
        if !root_path.is_dir() {
            return None;
        }
        let mut found = Vec::new();
        for rel in candidates {
            let p = root_path.join(rel);
            let Ok(text) = fs::read_to_string(&p) else { continue };
            for line in text.lines() {
                let line = line.trim();
                if line.is_empty() || line.starts_with('#') {
                    continue;
                }
                let Some((k, v)) = line.split_once('=') else { continue };
                if keys.contains(&k.trim()) {
                    let val = v.trim();
                    if parse_security_patch_date(val).is_some() {
                        found.push(val.to_owned());
                    }
                }
            }
        }
        found.into_iter().max()
    }
    [
        scan_prop(
            donor,
            &["system/system/build.prop", "system/build.prop"],
            &["ro.build.version.security_patch", "ro.system.build.version.security_patch"],
        ),
        scan_prop(
            donor,
            &["product/etc/build.prop", "product/build.prop"],
            &["ro.build.version.security_patch", "ro.product.build.version.security_patch"],
        ),
        scan_prop(
            base,
            &["vendor/build.prop", "vendor/etc/build.prop"],
            &["ro.vendor.build.security_patch", "ro.vendor.build.version.security_patch"],
        ),
    ]
}

fn patch_date(value: &Value) -> Option<&str> {
    let s = value.as_str()?;
    parse_security_patch_date(s).map(|_| s)
}

fn patch_report_for(value: &Value, expected_custom: Option<&str>) -> Option<Value> {
    if value["schema"] != 1 || value["status"] != "applied" {
        return None;
    }
    let mode = value.get("mode").and_then(Value::as_str).unwrap_or("max");
    let target = patch_date(&value["target"])?;
    let parts = value["partitions"].as_object()?;
    if parts.len() != 3 {
        return None;
    }
    let mut before = Vec::with_capacity(3);
    let mut rows = serde_json::Map::new();
    for part in ["system", "product", "vendor"] {
        let row = parts.get(part)?.as_object()?;
        if row.len() != 2 {
            return None;
        }
        let initial = patch_date(row.get("before")?)?;
        if patch_date(row.get("after")?)? != target {
            return None;
        }
        before.push(initial);
        rows.insert(part.to_string(), json!({"before": initial, "after": target}));
    }
    match expected_custom {
        Some(custom_date) => {
            if mode != "custom" || target != custom_date {
                return None;
            }
        }
        None => {
            if mode != "max" || before.into_iter().max()? != target {
                return None;
            }
        }
    }
    Some(json!({"schema": 1, "status": "applied", "mode": mode, "target": target, "partitions": rows}))
}

#[cfg(test)]
fn patch_report(value: &Value) -> Option<Value> {
    patch_report_for(value, None)
}

#[test]
fn security_patch_report_requires_exact_real_dates_and_the_actual_maximum() {
    let mut report = json!({
        "schema": 1,
        "status": "applied",
        "target": "2026-11-01",
        "project": "/private/project",
        "partitions": {
            "system": {"before": "2026-09-01", "after": "2026-11-01"},
            "product": {"before": "2026-09-01", "after": "2026-11-01"},
            "vendor": {"before": "2026-11-01", "after": "2026-11-01"}
        }
    });
    assert_eq!(patch_report(&report).unwrap()["partitions"], report["partitions"]);
    assert!(patch_report(&report).unwrap().get("project").is_none());
    report["partitions"]["vendor"]["before"] = json!("2026-02-29");
    assert!(patch_report(&report).is_none());
    report["partitions"]["vendor"]["before"] = json!("2026-12-01");
    assert!(patch_report(&report).is_none());
}

#[test]
fn security_patch_report_accepts_matching_custom_date_and_rejects_mismatch() {
    let custom = json!({
        "schema": 1,
        "status": "applied",
        "mode": "custom",
        "target": "2026-12-01",
        "project": "/private/project",
        "partitions": {
            "system": {"before": "2026-09-01", "after": "2026-12-01"},
            "product": {"before": "2026-09-01", "after": "2026-12-01"},
            "vendor": {"before": "2025-11-01", "after": "2026-12-01"}
        }
    });
    let checked = patch_report_for(&custom, Some("2026-12-01")).unwrap();
    assert_eq!(checked["mode"], "custom");
    assert_eq!(checked["target"], "2026-12-01");
    assert!(patch_report_for(&custom, None).is_none());
    assert!(patch_report_for(&custom, Some("2026-12-05")).is_none());
}

fn handle_request(mut request: Request, state: &ContextState, token: &str, resume: bool) -> Result<()> {
    let prefix = format!("/{token}/");
    let Some(path) = request.url().strip_prefix(&prefix).map(str::to_string) else {
        request.respond(Response::empty(StatusCode(403)))?;
        return Ok(());
    };
    if request.method() == &Method::Get {
        match path.as_str() {
            "job" => {
                let job = state.job.lock().unwrap().clone();
                return respond_json(
                    request,
                    json!({
                        "backend": "windows-native",
                        "action": job.action,
                        "job_id": job.job_id,
                        "resume": resume,
                        "retain_work": job.config.keep_work,
                        "transfers": job.transfers,
                        "security_patch_date": job.config.security_patch_date,
                        "runtime_build_id": job.pending_runtime_build_id.as_ref().unwrap_or(&job.runtime_build_id),
                        "resume_constraints": job.resume_constraints,
                        "base": job.config.base,
                        "donor": job.config.donor,
                        "host_out": state.out.to_string_lossy(),
                        "cpus": job.config.cpus,
                    }),
                );
            }
            "control" => {
                return respond_json(request, json!({"cancel": state.cancel.load(Ordering::SeqCst)}));
            }
            "inputs.tar" => {
                let config = state.job.lock().unwrap().config.clone();
                {
                    let mut job = state.job.lock().unwrap();
                    if job.action != "build" || job.input_requests > 0 && job.imported_complete {
                        request.respond(Response::empty(StatusCode(409)))?;
                        return Ok(());
                    }
                    job.input_requests += 1;
                }
                let (base, donor) = validate_inputs(&config)?;
                let roots = selected_roots(&base, &donor)?;
                let response = Response::new(
                    StatusCode(200),
                    vec![Header::from_bytes("Content-Type", "application/x-tar").unwrap()],
                    TarStream::new(roots, state.clone()),
                    None,
                    None,
                );
                request.respond(response)?;
                return Ok(());
            }
            _ => {}
        }
    } else if request.method() == &Method::Post && path == "event" {
        if request.body_length().is_none_or(|length| length > 2 * 1024 * 1024) {
            request.respond(Response::empty(StatusCode(413)))?;
            return Ok(());
        }
        let mut data = Vec::new();
        request.as_reader().take(2 * 1024 * 1024 + 1).read_to_end(&mut data)?;
        let event: Value = match serde_json::from_slice(&data) {
            Ok(v) => v,
            Err(_) => {
                request.respond(Response::empty(StatusCode(400)))?;
                return Ok(());
            }
        };
        if !event.is_object() {
            request.respond(Response::empty(StatusCode(400)))?;
            return Ok(());
        }
        if event["kind"] == "security-patch" {
            let expected_custom = state.job.lock().unwrap().config.security_patch_date.clone();
            let Some(report) = patch_report_for(&event["report"], expected_custom.as_deref()) else {
                request.respond(Response::empty(StatusCode(400)))?;
                return Ok(());
            };
            {
                let mut job = state.job.lock().unwrap();
                if event["job_id"].as_str() != Some(job.job_id.as_str())
                    || job.action != "build"
                    || !job.guest_ready
                    || job.security_patch.as_ref().is_some_and(|saved| *saved != report)
                {
                    request.respond(Response::empty(StatusCode(409)))?;
                    return Ok(());
                }
                job.security_patch = Some(report.clone());
            }
            state.save()?;
            state.emit(Event::SecurityPatch(report));
            request.respond(Response::empty(StatusCode(200)))?;
            return Ok(());
        }
        if event["kind"] == "direct-artifact" {
            let Some(logical) = event["path"].as_str() else {
                request.respond(Response::empty(StatusCode(400)))?;
                return Ok(());
            };
            let Some(expected_bytes) = event["bytes"].as_u64().filter(|&b| b > 0) else {
                request.respond(Response::empty(StatusCode(400)))?;
                return Ok(());
            };
            if validate_output(logical).is_err() || !fixed_output(logical) {
                request.respond(Response::empty(StatusCode(400)))?;
                return Ok(());
            }
            let target = match package::plain_path(&state.out.join(logical)) {
                Ok(p) => p,
                Err(_) => {
                    request.respond(Response::empty(StatusCode(400)))?;
                    return Ok(());
                }
            };
            let actual_bytes = fs::metadata(&target).ok().filter(|m| m.is_file()).map(|m| m.len());
            if actual_bytes != Some(expected_bytes) {
                state.error(format!(
                    "直通产物校验失败 {logical}: 期望 {expected_bytes} bytes, 实际 {:?}",
                    actual_bytes
                ));
                request.respond(Response::empty(StatusCode(409)))?;
                return Ok(());
            }
            state.append_event(&event, true)?;

            state.job.lock().unwrap().transfers.insert(logical.to_string(), expected_bytes);
            let row = json!({
                "original_path": logical,
                "stored_path": logical,
                "bytes": expected_bytes,
                "mode": "direct-artifact",
                "status": "completed",
                "time": now(),
            });
            let mut index = OpenOptions::new()
                .create(true)
                .append(true)
                .open(package::plain_path(&state.out.join("export-paths.jsonl"))?)?;
            serde_json::to_writer(&mut index, &row)?;
            index.write_all(b"\n")?;
            state.save()?;
            if logical.ends_with(".img") {
                state.emit(Event::Artifact {
                    path: target.to_string_lossy().into_owned(),
                    bytes: expected_bytes,
                });
                state.log(format!("IMG已直通生成: {logical} · {expected_bytes} bytes"));
            }
            request.respond(Response::empty(StatusCode(200)))?;
            return Ok(());
        }

        let kind = event["kind"].as_str().unwrap_or("");
        let mut save_job = false;
        let flush_event = matches!(
            kind,
            "ready" | "phase" | "error" | "cancelled" | "finished" | "log-batch"
        );
        state.append_event(&event, flush_event)?;
        match kind {
            "ready" => {
                accept_guest_ready(state, &event)?;
                state.log("Windows 原生引擎已就绪，全链路脱离虚拟机与 WSL 离线直通运行。");
                save_job = true;
            }
            "log" => state.log(event["text"].as_str().unwrap_or("")),
            "log-batch" => {
                if let Some(arr) = event["lines"].as_array() {
                    let lines: Vec<String> = arr.iter().filter_map(|v| v.as_str().map(str::to_owned)).collect();
                    state.log_batch(&lines);
                }
            }
            "phase" => {
                let label = event["label"].as_str().unwrap_or("unknown");
                if matches!(label, "import-inputs" | "stage-inputs") && event["status"] == "completed" {
                    let mut job = state.job.lock().unwrap();
                    job.imported_complete = true;
                    job.imported_bytes = event["logical_bytes"].as_u64().unwrap_or(job.imported_bytes);
                }
                state.emit(Event::Phase(label.into()));
                state.log(format!("阶段 {label} · {}", event["status"].as_str().unwrap_or("running")));
                save_job = true;
            }
            "space" => {
                let mut job = state.job.lock().unwrap();
                job.peak_guest_work_bytes = job
                    .peak_guest_work_bytes
                    .max(event["peak_work_disk_used_bytes"].as_u64().unwrap_or(0));
                job.imported_bytes = event["input_logical_bytes"].as_u64().unwrap_or(job.imported_bytes);
                job.last_guest_space = Some(event.clone());
            }
            "error" => {
                state.error(event["message"].as_str().unwrap_or("未知 worker 错误"));
                save_job = true;
            }
            "cancelled" => {
                state.log(format!("已取消: {}", event["message"].as_str().unwrap_or("正在保存阶段")));
                save_job = true;
            }
            "command" => state.log(format!(
                "{} 退出码 {} · {:.1}秒",
                event["label"].as_str().unwrap_or("command"),
                event["exit_code"],
                event["seconds"].as_f64().unwrap_or(0.0)
            )),
            "finished" => {
                state.job.lock().unwrap().guest_finished =
                    Some(event["status"].as_str().unwrap_or("failed").to_string());
                save_job = true;
            }
            _ => {}
        }
        if save_job {
            state.save()?;
        }
        request.respond(Response::empty(StatusCode(200)))?;
        return Ok(());
    } else if request.method() == &Method::Put && path.starts_with("output/") {
        return receive_output(request, state, &path[7..]);
    }
    request.respond(Response::empty(StatusCode(404)))?;
    Ok(())
}

fn fixed_output(path: &str) -> bool {
    IMAGE_PARTS.iter().any(|part| path == format!("out/images/{part}.img")) || path == "out/diagnostic.erofs"
}

fn validate_output(path: &str) -> Result<()> {
    let parts: Vec<&str> = path.split('/').collect();
    if parts.len() < 2
        || !["out", "records"].contains(&parts[0])
        || path.contains('\\')
        || path.contains('\0')
        || parts.iter().any(|v| v.is_empty() || *v == "." || *v == "..")
    {
        bail!("输出相对路径非法: {path}");
    }
    Ok(())
}

fn receive_output(mut request: Request, state: &ContextState, encoded: &str) -> Result<()> {
    let logical = match percent_decode_str(encoded).decode_utf8() {
        Ok(value) => value.to_string(),
        Err(_) => {
            request.respond(Response::empty(StatusCode(400)))?;
            return Ok(());
        }
    };
    if validate_output(&logical).is_err() {
        request.respond(Response::empty(StatusCode(400)))?;
        return Ok(());
    }
    let Some(size) = request.body_length().map(|v| v as u64) else {
        request.respond(Response::empty(StatusCode(411)))?;
        return Ok(());
    };
    if !fixed_output(&logical) && size > 512 * 1024 * 1024 {
        request.respond(Response::empty(StatusCode(413)))?;
        return Ok(());
    }
    {
        let mut in_flight = state.in_flight.lock().unwrap();
        if !in_flight.insert(logical.clone()) {
            request.respond(Response::empty(StatusCode(409)))?;
            return Ok(());
        }
    }
    let stored = if fixed_output(&logical) {
        logical.clone()
    } else {
        let sequence = {
            let mut job = state.job.lock().unwrap();
            job.next_export += 1;
            job.next_export
        };
        let name = logical.rsplit('/').next().unwrap_or("record");
        let cleaned: String = name
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() || "._-".contains(c) { c } else { '_' })
            .take(90)
            .collect();
        format!("records/files/{sequence:08}-{}", cleaned.trim_end_matches(['.', ' ']))
    };
    let durable_transfer = fixed_output(&logical)
        || matches!(
            logical.as_str(),
            "records/guest-state.json"
                | "records/export-summary.json"
                | "records/export-index.jsonl.gz"
                | "records/cleanup.json"
                | "records/space.jsonl"
                | "records/guest-events.jsonl"
                | "out/diagnostic.erofs"
        );
    let outcome = (|| -> Result<PathBuf> {
        let target = package::plain_path(&state.out.join(&stored))?;
        fs::create_dir_all(target.parent().context("输出无父目录")?)?;
        if fixed_output(&logical) && target.exists() {
            let complete = state.job.lock().unwrap().transfers.get(&logical).copied();
            if complete != Some(size) || fs::metadata(&target)?.len() != size {
                bail!("固定IMG已存在且不是已完成传输: {logical}");
            }
            let copied = io::copy(&mut request.as_reader().take(size), &mut io::sink())?;
            if copied != size {
                bail!("重复输出传输被截断");
            }
            return Ok(target);
        }
        let pending = package::plain_path(
            &target.with_file_name(format!("{}.receiving", target.file_name().unwrap().to_string_lossy())),
        )?;
        if pending.exists() {
            fs::remove_file(&pending)?;
        }
        let mut output = OpenOptions::new().write(true).create_new(true).open(&pending)?;
        let count = io::copy(&mut request.as_reader().take(size), &mut output)?;
        if count != size {
            bail!("输出传输被截断: {logical}, {count}/{size}");
        }
        if durable_transfer {
            output.sync_all()?;
        }
        drop(output);
        fs::rename(pending, &target)?;
        Ok(target)
    })();
    state.in_flight.lock().unwrap().remove(&logical);
    match outcome {
        Ok(target) => {
            state
                .job
                .lock()
                .unwrap()
                .transfers
                .insert(if fixed_output(&logical) { logical.clone() } else { stored.clone() }, size);
            let row = json!({
                "original_path": logical,
                "stored_path": stored,
                "bytes": size,
                "status": "completed",
                "time": now()
            });
            let mut index = OpenOptions::new()
                .create(true)
                .append(true)
                .open(package::plain_path(&state.out.join("export-paths.jsonl"))?)?;
            serde_json::to_writer(&mut index, &row)?;
            index.write_all(b"\n")?;
            if durable_transfer {
                state.save()?;
            }
            if fixed_output(&logical) && logical.ends_with(".img") {
                state.emit(Event::Artifact {
                    path: target.to_string_lossy().into_owned(),
                    bytes: size,
                });
                state.log(format!("IMG已导出: {logical} · {size} bytes"));
            }
            request.respond(Response::empty(StatusCode(200)))?;
        }
        Err(error) => {
            let message = format!("传输 {logical}: {error:#}");
            state.error(&message);
            if !state.cancel.load(Ordering::SeqCst) && !state.server_stop.load(Ordering::SeqCst) {
                state.mark_failure(message);
            }
            request.respond(Response::empty(StatusCode(500)))?;
        }
    }
    Ok(())
}

struct TarStream {
    rx: std::sync::mpsc::Receiver<Vec<u8>>,
    current: io::Cursor<Vec<u8>>,
    outcome: Arc<Mutex<Option<String>>>,
    stop: Arc<AtomicBool>,
}

impl TarStream {
    fn new(roots: Vec<(String, String, PathBuf)>, state: ContextState) -> Self {
        let (tx, rx) = std::sync::mpsc::sync_channel(4);
        let outcome = Arc::new(Mutex::new(None));
        let error = outcome.clone();
        let stop = state.server_stop.clone();
        std::thread::spawn(move || {
            let mut writer = TarWriter {
                tx,
                buffer: Vec::with_capacity(1024 * 1024),
                cancel: state.cancel.clone(),
            };
            let result = (|| -> Result<()> {
                let mut archive = tar::Builder::new(&mut writer);
                archive.follow_symlinks(false);
                for (label, partition, path) in roots {
                    state.log(format!("导入 {label}/{partition}"));
                    append_tar(&mut archive, &path, &format!("{label}/{partition}"), &state.cancel)?;
                }
                archive.finish()?;
                drop(archive);
                writer.flush()?;
                Ok(())
            })();
            if let Err(failure) = result {
                let message = format!("{failure:#}");
                *error.lock().unwrap() = Some(message.clone());
                if !state.cancel.load(Ordering::SeqCst) && !state.server_stop.load(Ordering::SeqCst) {
                    state.mark_failure(format!("输入导入: {message}"));
                }
                state.error(format!("输入导入: {message}"));
            }
        });
        Self {
            rx,
            current: io::Cursor::new(Vec::new()),
            outcome,
            stop,
        }
    }
}

impl Read for TarStream {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        loop {
            if self.stop.load(Ordering::SeqCst) {
                return Err(io::Error::new(io::ErrorKind::Interrupted, "本机传输已停止"));
            }
            let count = self.current.read(buffer)?;
            if count > 0 {
                return Ok(count);
            }
            match self.rx.recv_timeout(Duration::from_millis(250)) {
                Ok(next) => self.current = io::Cursor::new(next),
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => continue,
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    if let Some(error) = self.outcome.lock().unwrap().take() {
                        return Err(io::Error::other(error));
                    }
                    return Ok(0);
                }
            }
        }
    }
}

struct TarWriter {
    tx: std::sync::mpsc::SyncSender<Vec<u8>>,
    buffer: Vec<u8>,
    cancel: Arc<AtomicBool>,
}
impl Write for TarWriter {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if self.cancel.load(Ordering::SeqCst) {
            return Err(io::Error::new(io::ErrorKind::Interrupted, "输入传输已取消"));
        }
        self.buffer.extend_from_slice(bytes);
        if self.buffer.len() >= 1024 * 1024 {
            self.flush()?;
        }
        Ok(bytes.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        if !self.buffer.is_empty() {
            let next = std::mem::replace(&mut self.buffer, Vec::with_capacity(1024 * 1024));
            self.tx
                .send(next)
                .map_err(|_| io::Error::new(io::ErrorKind::BrokenPipe, "输入接收端退出"))?;
        }
        Ok(())
    }
}

fn append_tar<W: Write>(archive: &mut tar::Builder<W>, path: &Path, name: &str, cancel: &AtomicBool) -> Result<()> {
    if cancel.load(Ordering::SeqCst) {
        bail!("输入传输已取消");
    }
    let metadata = fs::symlink_metadata(path)?;
    let mut header = tar::Header::new_gnu();
    header.set_uid(0);
    header.set_gid(0);
    header.set_mtime(
        metadata
            .modified()
            .unwrap_or(UNIX_EPOCH)
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs(),
    );
    if metadata.file_type().is_symlink() {
        let link = fs::read_link(path)?;
        header.set_entry_type(tar::EntryType::Symlink);
        header.set_size(0);
        header.set_mode(0o777);
        header.set_cksum();
        archive.append_link(&mut header, name, link)?;
    } else if package::redirected(path)? {
        bail!("输入不能含目录联接或未知reparse point: {}", path.display());
    } else if metadata.is_dir() {
        header.set_entry_type(tar::EntryType::Directory);
        header.set_size(0);
        header.set_mode(0o755);
        header.set_cksum();
        archive.append_data(&mut header, name, io::empty())?;
        let mut entries = fs::read_dir(path)?.collect::<io::Result<Vec<_>>>()?;
        entries.sort_by_key(|v| v.file_name());
        for entry in entries {
            let child = entry.file_name().to_str().context("输入名称必须UTF8")?.to_string();
            append_tar(archive, &entry.path(), &format!("{name}/{child}"), cancel)?;
        }
    } else if metadata.is_file() {
        header.set_entry_type(tar::EntryType::Regular);
        header.set_size(metadata.len());
        header.set_mode(0o644);
        header.set_cksum();
        archive.append_data(&mut header, name, File::open(path)?)?;
    } else {
        bail!("不支持输入文件类型: {}", path.display());
    }
    Ok(())
}

fn retry_fs_remove(mut op: impl FnMut() -> io::Result<()>) -> io::Result<()> {
    let started = Instant::now();
    loop {
        match op() {
            Ok(()) => return Ok(()),
            Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(()),
            Err(err) => {
                let transient = cfg!(windows) && matches!(err.raw_os_error(), Some(5 | 32 | 33 | 145));
                if !transient || started.elapsed() >= Duration::from_millis(400) {
                    return Err(err);
                }
                std::thread::sleep(Duration::from_millis(25));
            }
        }
    }
}

#[cfg(windows)]
fn posix_delete_win(path: &Path, is_dir: bool) -> Result<()> {
    use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::Storage::FileSystem::{
        CreateFileW, DELETE, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT,
        FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING,
    };

    #[repr(C)]
    struct FileDispositionInfoEx {
        flags: u32,
    }

    const FILE_DISPOSITION_INFORMATION_EX: u32 = 64;
    // DELETE (0x01) | POSIX_SEMANTICS (0x02) | IGNORE_READONLY_ATTRIBUTE (0x10)
    const POSIX_DELETE_FLAGS: u32 = 0x0000_0013;

    let wide = package::wide_verbatim_path(path);
    let handle = unsafe {
        CreateFileW(
            wide.as_ptr(),
            DELETE,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            std::ptr::null(),
            OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS,
            std::ptr::null_mut(),
        )
    };
    if handle != INVALID_HANDLE_VALUE {
        let mut iosb = IoStatusBlock {
            status_or_pointer: std::ptr::null_mut(),
            information: 0,
        };
        let info = FileDispositionInfoEx {
            flags: POSIX_DELETE_FLAGS,
        };
        let status = unsafe {
            NtSetInformationFile(
                handle as *mut core::ffi::c_void,
                &mut iosb,
                &info as *const _ as *const core::ffi::c_void,
                std::mem::size_of::<FileDispositionInfoEx>() as u32,
                FILE_DISPOSITION_INFORMATION_EX,
            )
        };
        unsafe {
            CloseHandle(handle);
        }
        if status >= 0 {
            return Ok(());
        }
    } else {
        let err = unsafe { GetLastError() };
        if err == 2 || err == 3 {
            return Ok(());
        }
    }

    package::clear_win_readonly_system(path);
    if is_dir {
        retry_fs_remove(|| fs::remove_dir(path))
            .with_context(|| format!("清理工作目录失败: {}", path.display()))?;
    } else {
        retry_fs_remove(|| fs::remove_file(path))
            .with_context(|| format!("清理工作文件失败: {}", path.display()))?;
    }
    Ok(())
}

/// Safely removes an owned directory tree without following symlinks/junctions,
/// clearing Windows READONLY and SYSTEM attributes (such as Cygwin `!<symlink>`).
#[cfg(windows)]
fn remove_tree_force(path: &Path) -> Result<()> {
    use std::os::windows::fs::MetadataExt;

    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(err) => return Err(err.into()),
    };
    let root_attrs = meta.file_attributes();
    if meta.file_type().is_symlink() || (root_attrs & 0x400) != 0 {
        return posix_delete_win(path, (root_attrs & 0x10) != 0);
    }
    if !meta.is_dir() {
        return posix_delete_win(path, false);
    }

    let mut stack = vec![path.to_path_buf()];
    let mut dirs: Vec<PathBuf> = Vec::new();
    let mut files: Vec<PathBuf> = Vec::new();
    let mut dir_reparse_points: Vec<PathBuf> = Vec::new();

    while let Some(dir) = stack.pop() {
        dirs.push(dir.clone());
        let entries = match fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(err) if err.kind() == io::ErrorKind::NotFound => continue,
            Err(err) => return Err(err.into()),
        };
        for item in entries {
            let entry = match item {
                Ok(entry) => entry,
                Err(err) if err.kind() == io::ErrorKind::NotFound => continue,
                Err(err) => return Err(err.into()),
            };
            let child_path = entry.path();
            let ft = match entry.file_type() {
                Ok(ft) => ft,
                Err(err) if err.kind() == io::ErrorKind::NotFound => continue,
                Err(err) => return Err(err.into()),
            };
            if ft.is_symlink() {
                let is_dir_sym = fs::symlink_metadata(&child_path)
                    .map(|m| (m.file_attributes() & 0x10) != 0)
                    .unwrap_or(false);
                if is_dir_sym {
                    dir_reparse_points.push(child_path);
                } else {
                    files.push(child_path);
                }
            } else {
                let attrs = entry.metadata().ok().map(|m| m.file_attributes()).unwrap_or(0);
                if (attrs & 0x400) != 0 {
                    if (attrs & 0x10) != 0 {
                        dir_reparse_points.push(child_path);
                    } else {
                        files.push(child_path);
                    }
                } else if ft.is_dir() {
                    stack.push(child_path);
                } else {
                    files.push(child_path);
                }
            }
        }
    }

    if files.len() <= 64 {
        for file in &files {
            posix_delete_win(file, false)?;
        }
    } else {
        let workers = files.len().min(12);
        let chunk_size = (files.len() + workers - 1) / workers;
        let first_err: Result<()> = std::thread::scope(|scope| {
            let handles: Vec<_> = files
                .chunks(chunk_size)
                .map(|chunk| {
                    scope.spawn(move || -> Result<()> {
                        for file in chunk {
                            posix_delete_win(file, false)?;
                        }
                        Ok(())
                    })
                })
                .collect();
            let mut result = Ok(());
            for handle in handles {
                match handle.join() {
                    Ok(Ok(())) => {}
                    Ok(Err(err)) if result.is_ok() => result = Err(err),
                    Ok(Err(_)) => {}
                    Err(_) if result.is_ok() => result = Err(anyhow::anyhow!("并行清理文件线程异常退出")),
                    Err(_) => {}
                }
            }
            result
        });
        first_err?;
    }

    for rp in &dir_reparse_points {
        posix_delete_win(rp, true)?;
    }
    for dir in dirs.iter().rev() {
        posix_delete_win(dir, true)?;
    }
    Ok(())
}

#[cfg(not(windows))]
fn remove_tree_force(path: &Path) -> Result<()> {
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(err) => return Err(err.into()),
    };
    package::clear_win_readonly_system(path);
    if meta.file_type().is_symlink() || package::redirected(path)? {
        retry_fs_remove(|| fs::remove_file(path))?;
        return Ok(());
    }
    if meta.is_dir() {
        for entry in fs::read_dir(path)? {
            let entry = entry?;
            remove_tree_force(&entry.path())?;
        }
        retry_fs_remove(|| fs::remove_dir(path))
            .with_context(|| format!("清理工作目录失败: {}", path.display()))?;
    } else {
        retry_fs_remove(|| fs::remove_file(path))
            .with_context(|| format!("清理工作文件失败: {}", path.display()))?;
    }
    Ok(())
}

fn cleanup_owned(state: &ContextState, keep_work: bool) -> Result<()> {
    let job = state.job.lock().unwrap().clone();
    if keep_work {
        state.job.lock().unwrap().cleanup = Some(json!({"status": "preserved", "reason": "keep_work"}));
        state.save()?;
        return Ok(());
    }
    if job.status != "completed" {
        bail!("只能清理已成功作业的临时盘");
    }
    if job.action == "build" {
        complete_images(&state.out, &job)?;
    }
    state.emit(Event::Phase("cleanup".into()));
    let runtime = package::plain_path(&state.out.join("runtime"))?;
    if !runtime.exists() {
        return Ok(());
    }
    let marker_path = package::plain_path(&runtime.join(".op13-owned.json"))?;
    let marker: Value = serde_json::from_reader(File::open(&marker_path)?)?;
    if marker["owner"] != OWNER || marker["job_id"] != job.job_id {
        bail!("清理盘归属不符");
    }
    let entries = fs::read_dir(&runtime)?.collect::<io::Result<Vec<_>>>()?;
    if entries.iter().any(|entry| {
        !["work", "work.qcow2", "tmp", ".op13-owned.json"].contains(&entry.file_name().to_string_lossy().as_ref())
    }) {
        bail!("临时盘目录含未知文件，停止清理");
    }
    for entry in &entries {
        if package::redirected(&entry.path())? {
            bail!("临时盘目录含非法链接，停止清理");
        }
    }

    let mut released_bytes = 0u64;
    let mut removed_paths: Vec<String> = Vec::new();

    if marker["external_ntfs_work"].as_bool().unwrap_or(false) {
        if let Some(ext_work_str) = marker["work_dir"].as_str() {
            let ext_work = package::plain_path(Path::new(ext_work_str))?;
            if !separate(&ext_work, &state.out) {
                bail!("外部工作目录与输出目录重叠，停止清理");
            }
            let ext_container = marker["work_container"]
                .as_str()
                .map(|s| package::plain_path(Path::new(s)))
                .transpose()?;
            if ext_work.exists() || ext_container.as_ref().is_some_and(|c| c.exists()) {
                let guest_marker = ext_work.join(".op13-guest-owned.json");
                let guest_id = File::open(&guest_marker)
                    .ok()
                    .and_then(|f| serde_json::from_reader::<_, Value>(f).ok())
                    .and_then(|v| v["job_id"].as_str().map(str::to_owned));
                if let Some(ref found_id) = guest_id {
                    if found_id != &job.job_id {
                        bail!("外部工作目录 guest 归属不符，停止清理");
                    }
                }
                let container_ok = ext_container
                    .as_ref()
                    .and_then(|c| File::open(c.join(".op13-work-owned.json")).ok())
                    .and_then(|f| serde_json::from_reader::<_, Value>(f).ok())
                    .is_some_and(|v| v["owner"] == OWNER && v["job_id"] == job.job_id);
                if guest_id.as_deref() != Some(job.job_id.as_str()) && !container_ok {
                    bail!("外部工作目录缺少归属凭据，停止清理");
                }
                if let Some(ref container) = ext_container {
                    if container.exists() {
                        let c_entries = fs::read_dir(container)?.collect::<io::Result<Vec<_>>>()?;
                        if c_entries.iter().any(|e| {
                            !["work", "tmp", ".op13-work-owned.json"]
                                .contains(&e.file_name().to_string_lossy().as_ref())
                        }) {
                            bail!("外部工作容器含未知文件，停止清理");
                        }
                        released_bytes += scan_work_dir_fast(container).allocated_bytes;
                        remove_tree_force(container)?;
                        removed_paths.push(container.to_string_lossy().into_owned());
                        if let Some(parent) = container.parent() {
                            let _ = fs::remove_dir(parent);
                        }
                    }
                } else if ext_work.exists() {
                    released_bytes += scan_work_dir_fast(&ext_work).allocated_bytes;
                    remove_tree_force(&ext_work)?;
                    removed_paths.push(ext_work.to_string_lossy().into_owned());
                }
            }
        }
    }

    for sub in ["work", "tmp"] {
        let dir = runtime.join(sub);
        if dir.exists() {
            released_bytes += scan_work_dir_fast(&dir).allocated_bytes;
            remove_tree_force(&dir)?;
            removed_paths.push(format!("runtime/{sub}"));
        }
    }

    let qcow = package::plain_path(&runtime.join("work.qcow2"))?;
    if qcow.is_file() {
        released_bytes += allocated_size(&qcow, fs::metadata(&qcow)?.len())?;
        package::clear_win_readonly_system(&qcow);
        retry_fs_remove(|| fs::remove_file(&qcow))?;
        removed_paths.push("runtime/work.qcow2".into());
    }

    package::clear_win_readonly_system(&marker_path);
    retry_fs_remove(|| fs::remove_file(&marker_path))?;
    removed_paths.push("runtime/.op13-owned.json".into());
    retry_fs_remove(|| fs::remove_dir(&runtime))?;

    state.job.lock().unwrap().cleanup = Some(json!({
        "status": "removed",
        "owned_files": removed_paths,
        "allocated_bytes_released": released_bytes,
        "shared_runtime_retained": true,
    }));
    state.save()?;
    state.log(format!(
        "已清理本作业临时工作文件 {:.2} GiB，IMG与日志已保留。",
        released_bytes as f64 / GIB as f64
    ));
    Ok(())
}

pub fn cleanup_cli(config: &Config) -> Result<()> {
    let out = package::plain_path(Path::new(&config.out))?;
    let job: Job = serde_json::from_reader(File::open(package::plain_path(&out.join("job.json"))?)?)?;
    if job.schema != 1 || job.owner != OWNER {
        bail!("该目录不是本工具作业");
    }
    let job_lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(package::plain_path(&out.join(".op13-job.lock"))?)?;
    job_lock.try_lock_exclusive().context("该作业正在运行，不能清理")?;
    let (tx, _rx) = std::sync::mpsc::channel();
    let state = ContextState {
        out: out.clone(),
        job: Arc::new(Mutex::new(job)),
        tx,
        log: Arc::new(Mutex::new(
            OpenOptions::new()
                .create(true)
                .append(true)
                .open(package::plain_path(&out.join("terminal.log"))?)?,
        )),
        events_log: Arc::new(Mutex::new(None)),
        cancel: Arc::new(AtomicBool::new(false)),
        server_stop: Arc::new(AtomicBool::new(false)),
        in_flight: Arc::new(Mutex::new(HashSet::new())),
        host_failure: Arc::new(Mutex::new(None)),
        work_sample_cache: Arc::new(Mutex::new((None, Usage::default()))),
    };
    cleanup_owned(&state, false)?;
    FileExt::unlock(&job_lock)?;
    println!("本作业临时文件清理完成: {}", out.display());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exports_reject_path_escapes() {
        for path in [
            "../x",
            "records/../x",
            "records//x",
            "records\\x",
            "out/.\\x",
            "input/x",
            "records/./x",
            "records/\0x",
        ] {
            assert!(validate_output(path).is_err(), "{path}");
        }
        assert!(validate_output("records/logs/CON:a:b.patch").is_ok());
    }

    #[test]
    fn path_overlap_is_detected() {
        assert!(!separate(Path::new("C:/ROM"), Path::new("C:/ROM/job")));
        assert!(separate(Path::new("C:/ROM"), Path::new("C:/ROM2")));
        #[cfg(windows)]
        assert!(!separate(Path::new("C:/ROM"), Path::new("c:/rom")));
    }

    #[test]
    fn only_five_images_have_fixed_names() {
        assert!(fixed_output("out/images/product.img"));
        assert!(!fixed_output("records/CON.img"));
        assert!(!fixed_output("out/images/boot.img"));
    }

    #[test]
    fn output_sampling_survives_renamed_receiving_file_but_input_scan_is_strict() {
        let fixture = Fixture::new("running", "diagnose");
        let pending = fixture.path("record.log.receiving");
        let completed = fixture.path("record.log");
        fs::write(&pending, b"acknowledged record").unwrap();
        let enumerated = vec![pending.clone(), completed.clone()];
        fs::rename(&pending, &completed).unwrap();
        let usage = scan_paths(enumerated, &AtomicBool::new(false), true).unwrap();
        assert_eq!(usage.files, 1);
        assert_eq!(usage.logical_bytes, b"acknowledged record".len() as u64);
        assert!(scan_paths(vec![pending], &AtomicBool::new(false), false).is_err());
    }

    struct Fixture {
        state: ContextState,
    }
    impl Fixture {
        fn new(status: &str, action: &str) -> Self {
            let mut random = [0u8; 8];
            rand::rng().fill_bytes(&mut random);
            let out = std::env::temp_dir().join(format!(
                "op13-engine-test-{}-{}",
                std::process::id(),
                hex(&random)
            ));
            fs::create_dir_all(out.join("runtime")).unwrap();
            let mut config = Config::default();
            config.out = out.to_string_lossy().into_owned();
            let job: Job = serde_json::from_value(json!({
                "schema": 1,
                "owner": OWNER,
                "job_id": "fixture",
                "runtime_build_id": "test",
                "status": status,
                "action": action,
                "config": config,
                "created_at": now(),
                "updated_at": now(),
                "transfers": {},
            }))
            .unwrap();
            fs::write(out.join("runtime/work.qcow2"), b"owned test disk").unwrap();
            fs::write(
                out.join("runtime/.op13-owned.json"),
                serde_json::to_vec(&json!({"owner": OWNER, "job_id": "fixture"})).unwrap(),
            )
            .unwrap();
            let (tx, _rx) = std::sync::mpsc::channel();
            let state = ContextState {
                log: Arc::new(Mutex::new(File::create(out.join("terminal.log")).unwrap())),
                events_log: Arc::new(Mutex::new(None)),
                out,
                job: Arc::new(Mutex::new(job)),
                tx,
                cancel: Arc::new(AtomicBool::new(false)),
                server_stop: Arc::new(AtomicBool::new(false)),
                in_flight: Arc::new(Mutex::new(HashSet::new())),
                host_failure: Arc::new(Mutex::new(None)),
                work_sample_cache: Arc::new(Mutex::new((None, Usage::default()))),
            };
            Self { state }
        }
        fn path(&self, name: &str) -> PathBuf {
            self.state.out.join(name)
        }
    }
    impl Drop for Fixture {
        fn drop(&mut self) {
            let replacement = OpenOptions::new()
                .write(true)
                .open(if cfg!(windows) { "NUL" } else { "/dev/null" })
                .unwrap();
            *self.state.log.lock().unwrap() = replacement;
            *self.state.events_log.lock().unwrap() = None;
            let _ = remove_tree_force(&self.state.out);
        }
    }

    #[test]
    #[cfg(windows)]
    fn ntfs_volume_detection_and_case_sensitivity_work_across_elevation_modes() {
        let mut random = [0u8; 6];
        rand::rng().fill_bytes(&mut random);
        let dir = std::env::temp_dir().join(format!("op13-cs-test-{}-{}", std::process::id(), hex(&random)));
        fs::create_dir_all(&dir).unwrap();
        assert!(is_ntfs_volume(&dir), "Windows temp_dir on NTFS must be detected as NTFS");
        if Path::new(r"G:\").exists() {
            // Read-only volume check on non-NTFS drive if present (e.g. G:\ exFAT -> false).
            assert!(!is_ntfs_volume(Path::new(r"G:\")));
        }
        if enable_ntfs_case_sensitivity(&dir) {
            fs::write(dir.join("AndroidCase"), b"upper").unwrap();
            fs::write(dir.join("androidcase"), b"lower").unwrap();
            assert_eq!(fs::read(dir.join("AndroidCase")).unwrap(), b"upper");
            assert_eq!(fs::read(dir.join("androidcase")).unwrap(), b"lower");
            assert!(enable_ntfs_case_sensitivity(&dir));
        }
        let container = dir.join("ntfs-container");
        let fake_out = dir.join("fake-out");
        let (work_dir, tmp_dir, _cs) =
            try_create_ntfs_container(&container, "job-cs-test", &fake_out, 1024, &[&fake_out]).unwrap();
        assert!(work_dir.is_dir());
        assert!(tmp_dir.is_dir());
        assert!(container.join(".op13-work-owned.json").is_file());
        remove_tree_force(&dir).unwrap();
    }

    #[test]
    #[cfg(windows)]
    fn cleanup_removes_native_work_readonly_system_files_and_external_ntfs_work() {
        use windows_sys::Win32::Storage::FileSystem::{
            SetFileAttributesW, FILE_ATTRIBUTE_READONLY, FILE_ATTRIBUTE_SYSTEM,
        };

        let fixture = Fixture::new("completed", "build");
        fs::remove_file(fixture.path("runtime/work.qcow2")).unwrap();
        fs::create_dir_all(fixture.path("out/images")).unwrap();
        for part in IMAGE_PARTS {
            let name = format!("out/images/{part}.img");
            fs::write(fixture.path(&name), b"native erofs image").unwrap();
            fixture.state.job.lock().unwrap().transfers.insert(name, 18);
        }

        let mut random = [0u8; 6];
        rand::rng().fill_bytes(&mut random);
        let ext_parent = std::env::temp_dir().join(format!("op13-ext-work-{}-{}", std::process::id(), hex(&random)));
        let ext_container = ext_parent.join("fixture");
        let ext_work = ext_container.join("work");
        fs::create_dir_all(ext_work.join("project/system/bin")).unwrap();
        fs::write(
            ext_container.join(".op13-work-owned.json"),
            serde_json::to_vec(&json!({"schema": 1, "owner": OWNER, "job_id": "fixture"})).unwrap(),
        )
        .unwrap();
        fs::write(
            ext_work.join(".op13-guest-owned.json"),
            serde_json::to_vec(&json!({"schema": 1, "job_id": "fixture"})).unwrap(),
        )
        .unwrap();
        let ro_file = ext_work.join("project/system/bin/readonly.bin");
        let sys_link = ext_work.join("project/system/bin/sh");
        fs::write(&ro_file, b"readonly").unwrap();
        fs::write(&sys_link, b"!<symlink>bash\0").unwrap();
        unsafe {
            let ro_wide = package::wide_verbatim_path(&ro_file);
            let sys_wide = package::wide_verbatim_path(&sys_link);
            assert_ne!(SetFileAttributesW(ro_wide.as_ptr(), FILE_ATTRIBUTE_READONLY), 0);
            assert_ne!(SetFileAttributesW(sys_wide.as_ptr(), FILE_ATTRIBUTE_SYSTEM), 0);
        }

        fs::write(
            fixture.path("runtime/.op13-owned.json"),
            serde_json::to_vec(&json!({
                "owner": OWNER,
                "job_id": "fixture",
                "backend": "windows-native",
                "work_dir": ext_work.to_string_lossy(),
                "work_container": ext_container.to_string_lossy(),
                "external_ntfs_work": true,
            }))
            .unwrap(),
        )
        .unwrap();

        cleanup_owned(&fixture.state, false).unwrap();
        assert!(!fixture.path("runtime").exists());
        assert!(!ext_container.exists());
    }

    #[test]
    fn direct_artifact_bridge_validates_file_size_and_acknowledges_image() {
        use std::net::TcpStream;
        let (tx, rx) = std::sync::mpsc::channel();
        let mut fixture = Fixture::new("running", "build");
        fixture.state.tx = tx;
        fs::create_dir_all(fixture.path("out/images")).unwrap();
        fs::write(fixture.path("out/images/vendor.img"), b"0123456789abcdef").unwrap();

        let server = Server::http_with_io_timeout(("127.0.0.1", 0), Duration::from_secs(2)).unwrap();
        let addr = server.server_addr().to_ip().unwrap();

        // 1. Mismatched length must be rejected (409).
        let bad_body = serde_json::to_vec(&json!({
            "kind": "direct-artifact",
            "path": "out/images/vendor.img",
            "bytes": 999
        }))
        .unwrap();
        let mut client = TcpStream::connect(addr).unwrap();
        write!(
            client,
            "POST /tok/event HTTP/1.1\r\nHost: localhost\r\nContent-Length: {}\r\n\r\n",
            bad_body.len()
        )
        .unwrap();
        client.write_all(&bad_body).unwrap();
        let req = server.recv_timeout(Duration::from_secs(1)).unwrap().unwrap();
        handle_request(req, &fixture.state, "tok", false).unwrap();
        assert!(fixture.state.job.lock().unwrap().transfers.is_empty());

        // 2. Exact length must be recorded in transfers, export-paths.jsonl, and Event::Artifact.
        let good_body = serde_json::to_vec(&json!({
            "kind": "direct-artifact",
            "path": "out/images/vendor.img",
            "bytes": 16
        }))
        .unwrap();
        let mut client2 = TcpStream::connect(addr).unwrap();
        write!(
            client2,
            "POST /tok/event HTTP/1.1\r\nHost: localhost\r\nContent-Length: {}\r\n\r\n",
            good_body.len()
        )
        .unwrap();
        client2.write_all(&good_body).unwrap();
        let req2 = server.recv_timeout(Duration::from_secs(1)).unwrap().unwrap();
        handle_request(req2, &fixture.state, "tok", false).unwrap();
        assert_eq!(
            fixture.state.job.lock().unwrap().transfers.get("out/images/vendor.img"),
            Some(&16)
        );
        let events: Vec<Event> = rx.try_iter().collect();
        assert!(events.iter().any(|ev| matches!(ev, Event::Artifact { bytes: 16, .. })));
    }

    #[test]
    #[cfg(windows)]
    fn job_object_terminates_spawned_child_tree_on_kill() {
        let mut cmd = hidden_command(Path::new(r"C:\Windows\System32\cmd.exe"));
        cmd.args(["/C", "ping -n 30 127.0.0.1 >NUL"]);
        let mut child = OwnedJobChild::spawn(cmd).unwrap();
        std::thread::sleep(Duration::from_millis(80));
        assert!(child.try_wait().unwrap().is_none());
        let started = Instant::now();
        let _ = child.kill_tree().unwrap();
        assert!(started.elapsed() < Duration::from_secs(2));
    }

    #[test]
    #[cfg(windows)]
    fn job_save_survives_a_reader_that_temporarily_blocks_replacement() {
        use std::os::windows::fs::OpenOptionsExt;
        let fixture = Fixture::new("running", "diagnose");
        fixture.state.save().unwrap();
        let original = fs::read(fixture.path("job.json")).unwrap();
        let blocker = OpenOptions::new().read(true).share_mode(3).open(fixture.path("job.json")).unwrap();
        fixture.state.job.lock().unwrap().status = "completed".into();
        let context = fixture.state.clone();
        let writer = std::thread::spawn(move || context.save());
        let deadline = Instant::now() + Duration::from_secs(1);
        while !fixture.path("job.json.writing").exists() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(5));
        }
        assert!(fixture.path("job.json.writing").exists());
        std::thread::sleep(Duration::from_millis(80));
        assert!(!writer.is_finished());
        assert_eq!(fs::read(fixture.path("job.json")).unwrap(), original);
        drop(blocker);
        writer.join().unwrap().unwrap();
        let saved: Job = serde_json::from_reader(File::open(fixture.path("job.json")).unwrap()).unwrap();
        assert_eq!(saved.status, "completed");
        assert!(!fixture.path("job.json.writing").exists());
    }

    #[test]
    #[cfg(windows)]
    fn blocked_job_save_is_bounded_and_keeps_both_complete_states() {
        use std::os::windows::fs::OpenOptionsExt;
        let fixture = Fixture::new("running", "diagnose");
        fixture.state.save().unwrap();
        let original = fs::read(fixture.path("job.json")).unwrap();
        let blocker = OpenOptions::new().read(true).share_mode(3).open(fixture.path("job.json")).unwrap();
        fixture.state.job.lock().unwrap().status = "completed".into();
        let started = Instant::now();
        let error = fixture.state.save().unwrap_err();
        assert!(started.elapsed() < Duration::from_secs(5));
        assert!(format!("{error:#}").contains("job.json"));
        assert_eq!(fs::read(fixture.path("job.json")).unwrap(), original);
        let pending: Job = serde_json::from_reader(File::open(fixture.path("job.json.writing")).unwrap()).unwrap();
        assert_eq!(pending.status, "completed");
        drop(blocker);
    }

    #[test]
    #[cfg(windows)]
    fn path_boundaries_reject_verbatim_aliases_of_inputs() {
        assert!(!separate(Path::new("E:\\ROM"), Path::new("\\\\?\\E:\\ROM\\output")));
        assert!(!separate(Path::new("\\\\?\\E:\\ROM"), Path::new("e:/rom/output")));
        assert!(!separate(
            Path::new("\\\\?\\UNC\\server\\share\\ROM"),
            Path::new("\\\\server\\share\\ROM\\output")
        ));
        assert!(separate(Path::new("\\\\?\\E:\\ROM"), Path::new("E:\\ROM-output")));
    }

    #[test]
    fn cleanup_requires_success_and_all_five_acknowledged_images() {
        let failed = Fixture::new("failed", "diagnose");
        assert!(cleanup_owned(&failed.state, false).is_err());
        assert!(failed.path("runtime/work.qcow2").is_file());
        let missing_image = Fixture::new("completed", "build");
        assert!(cleanup_owned(&missing_image.state, false).is_err());
        assert!(missing_image.path("runtime/work.qcow2").is_file());
    }

    #[test]
    fn cleanup_rejects_foreign_marker_or_unexpected_file_before_deleting() {
        let foreign = Fixture::new("completed", "diagnose");
        fs::write(
            foreign.path("runtime/.op13-owned.json"),
            br#"{"owner":"other","job_id":"fixture"}"#,
        )
        .unwrap();
        assert!(cleanup_owned(&foreign.state, false).is_err());
        assert!(foreign.path("runtime/work.qcow2").is_file());
        let unexpected = Fixture::new("completed", "diagnose");
        fs::write(unexpected.path("runtime/user-note.txt"), b"retain").unwrap();
        assert!(cleanup_owned(&unexpected.state, false).is_err());
        assert_eq!(fs::read(unexpected.path("runtime/user-note.txt")).unwrap(), b"retain");
        assert!(unexpected.path("runtime/work.qcow2").is_file());
    }

    #[test]
    fn cleanup_is_idempotent_and_preserves_acknowledged_images_and_user_files() {
        let fixture = Fixture::new("completed", "build");
        fs::create_dir_all(fixture.path("out/images")).unwrap();
        for part in IMAGE_PARTS {
            let name = format!("out/images/{part}.img");
            fs::write(fixture.path(&name), b"exported image fixture").unwrap();
            fixture.state.job.lock().unwrap().transfers.insert(name, 22);
        }
        fs::write(fixture.path("user-note.txt"), b"retain").unwrap();
        cleanup_owned(&fixture.state, false).unwrap();
        cleanup_owned(&fixture.state, false).unwrap();
        assert!(!fixture.path("runtime").exists());
        complete_images(&fixture.state.out, &fixture.state.job.lock().unwrap()).unwrap();
        assert_eq!(fs::read(fixture.path("user-note.txt")).unwrap(), b"retain");
        assert!(fixture.path("terminal.log").is_file());
    }

    #[test]
    fn incomplete_or_modified_export_prevents_resume() {
        let fixture = Fixture::new("failed", "build");
        fs::create_dir_all(fixture.path("out/images")).unwrap();
        fs::write(fixture.path("out/images/system.img"), b"short").unwrap();
        fixture
            .state
            .job
            .lock()
            .unwrap()
            .transfers
            .insert("out/images/system.img".into(), 9);
        assert!(verify_transfers(&fixture.state).is_err());
        assert!(fixture.path("runtime/work.qcow2").is_file());
    }

    #[test]
    fn runtime_upgrade_requires_saved_unstarted_patch_stages() {
        let fixture = Fixture::new("cancelled", "build");
        let manifest = json!({"resume_requires_unstarted_stages": ["patch:privacy"]});
        assert!(verify_upgrade_stages(&fixture.state, &manifest).is_err());
        fs::create_dir_all(fixture.path("records/files")).unwrap();
        let stored = "records/files/00000001-guest-state.json";
        for status in [None, Some("running"), Some("cancelled"), Some("failed"), Some("succeeded")] {
            let stages = status.map_or(
                json!({"patch:wallet": {"status": "cancelled"}}),
                |status| json!({"patch:privacy": {"status": status}}),
            );
            let body = serde_json::to_vec(&json!({
                "schema": 2,
                "job_id": "fixture",
                "action": "build",
                "phase_order": ["wallet", "privacy"],
                "stages": stages
            }))
            .unwrap();
            fs::write(fixture.path(stored), &body).unwrap();
            fixture
                .state
                .job
                .lock()
                .unwrap()
                .transfers
                .insert(stored.into(), body.len() as u64);
            fs::write(
                fixture.path("export-paths.jsonl"),
                format!(
                    "{}\n",
                    json!({
                        "original_path": "records/guest-state.json",
                        "stored_path": stored,
                        "bytes": body.len(),
                        "status": "completed"
                    })
                ),
            )
            .unwrap();
            assert_eq!(verify_upgrade_stages(&fixture.state, &manifest).is_ok(), status.is_none());
        }
        fixture.state.job.lock().unwrap().job_id = "other-job".into();
        assert!(verify_upgrade_stages(&fixture.state, &manifest).is_err());
        let diagnostic = Fixture::new("cancelled", "diagnose");
        assert!(verify_upgrade_stages(&diagnostic.state, &manifest).is_ok());
    }

    #[test]
    fn runtime_upgrade_retries_only_a_stopped_camera_before_any_later_stage() {
        let fixture = Fixture::new("failed", "build");
        fs::create_dir_all(fixture.path("records/files")).unwrap();
        let manifest = json!({
            "resume_requires_unfinished_stages": ["patch:camera"],
            "phases": ["display-stack", "camera", "xiaomi-camera", "dolby", "policy"]
        });
        let stored = "records/files/00000001-guest-state.json";
        let check = |stages: Value, phase_order: Value| {
            let body = serde_json::to_vec(&json!({
                "schema": 2,
                "job_id": "fixture",
                "action": "build",
                "phase_order": phase_order,
                "stages": stages
            }))
            .unwrap();
            fs::write(fixture.path(stored), &body).unwrap();
            fixture
                .state
                .job
                .lock()
                .unwrap()
                .transfers
                .insert(stored.into(), body.len() as u64);
            fs::write(
                fixture.path("export-paths.jsonl"),
                format!(
                    "{}\n",
                    json!({
                        "original_path": "records/guest-state.json",
                        "stored_path": stored,
                        "bytes": body.len(),
                        "status": "completed"
                    })
                ),
            )
            .unwrap();
            verify_upgrade_stages(&fixture.state, &manifest).is_ok()
        };
        let order = json!(["display-stack", "camera", "xiaomi-camera", "dolby", "policy"]);
        for status in [
            None,
            Some("failed"),
            Some("cancelled"),
            Some("interrupted"),
            Some("running"),
            Some("succeeded"),
            Some("unknown"),
        ] {
            let stages = status.map_or(
                json!({"patch:display-stack": {"status": "succeeded"}}),
                |status| {
                    json!({
                        "patch:display-stack": {"status": "succeeded"},
                        "patch:camera": {"status": status}
                    })
                },
            );
            assert_eq!(
                check(stages, order.clone()),
                matches!(status, None | Some("failed" | "cancelled" | "interrupted"))
            );
        }
        for later in ["patch:xiaomi-camera", "patch:dolby", "patch:policy", "pack:system", "patch:unknown"] {
            let mut stages = json!({"patch:camera": {"status": "failed"}});
            stages[later] = json!({"status": "cancelled"});
            assert!(!check(stages, order.clone()), "{later}");
        }
        assert!(!check(
            json!({"patch:camera": {"status": "failed"}, "patch:display-stack": {"status": "running"}}),
            order.clone()
        ));
        assert!(!check(json!({}), json!(["display-stack", "dolby"])));
        assert!(!check(json!({}), json!(["camera", "camera", "dolby"])));
        fixture.state.job.lock().unwrap().transfers.clear();
        assert!(verify_upgrade_stages(&fixture.state, &manifest).is_err());
    }

    #[test]
    fn runtime_upgrade_stays_pending_until_the_guest_confirms_real_stage_constraints() {
        let fixture = Fixture::new("failed", "build");
        {
            let mut job = fixture.state.job.lock().unwrap();
            job.runtime_build_id = "guest13".into();
            job.pending_runtime_build_id = Some("guest14".into());
            job.resume_constraints = json!({
                "schema": 1,
                "from_build_id": "guest13",
                "to_build_id": "guest14",
                "phase_order": ["camera", "dolby"],
                "unstarted_stages": [],
                "unfinished_stages": ["patch:camera"]
            });
        }
        fixture.state.save().unwrap();
        let persisted: Job = serde_json::from_reader(File::open(fixture.path("job.json")).unwrap()).unwrap();
        assert_eq!(persisted.runtime_build_id, "guest13");
        assert_eq!(persisted.pending_runtime_build_id.as_deref(), Some("guest14"));
        for event in [
            json!({"kind": "ready"}),
            json!({"kind": "ready", "runtime_build_id": "guest14"}),
            json!({"kind": "ready", "runtime_build_id": "other", "resume_constraints_validated": true}),
        ] {
            assert!(accept_guest_ready(&fixture.state, &event).is_err());
            let job = fixture.state.job.lock().unwrap();
            assert_eq!(job.runtime_build_id, "guest13");
            assert!(!job.guest_ready);
            assert!(job.attempts.is_empty());
        }
        accept_guest_ready(
            &fixture.state,
            &json!({
                "kind": "ready",
                "runtime_build_id": "guest14",
                "resume_constraints_validated": true
            }),
        )
        .unwrap();
        let job = fixture.state.job.lock().unwrap();
        assert_eq!(job.runtime_build_id, "guest14");
        assert!(job.pending_runtime_build_id.is_none());
        assert!(job.resume_constraints.is_null());
        assert!(job.guest_ready);
        assert_eq!(job.attempts.len(), 1);
    }

    #[test]
    fn bridge_idle_timeout_bounds_a_truncated_image_without_large_allocation() {
        use std::net::{Shutdown, TcpStream};
        let fixture = Fixture::new("running", "build");
        let server = Server::http_with_io_timeout(("127.0.0.1", 0), Duration::from_millis(150)).unwrap();
        let address = server.server_addr().to_ip().unwrap();
        let mut client = TcpStream::connect(address).unwrap();
        client
            .write_all(b"PUT /token/output/out/images/system.img HTTP/1.1\r\nHost: localhost\r\nContent-Length: 1073741824\r\n\r\nx")
            .unwrap();
        let request = server.recv_timeout(Duration::from_secs(1)).unwrap().unwrap();
        let started = Instant::now();
        let _ = receive_output(request, &fixture.state, "out/images/system.img");
        assert!(started.elapsed() < Duration::from_secs(3));
        assert!(fixture.state.job.lock().unwrap().transfers.is_empty());
        assert!(fixture.state.check_host().is_err());
        assert!(!fixture.path("out/images/system.img").exists());
        assert!(fixture.state.in_flight.lock().unwrap().is_empty());
        let _ = client.shutdown(Shutdown::Both);
    }

    #[test]
    fn log_batch_writes_terminal_log_and_skips_job_save_for_noisy_events() {
        use std::net::TcpStream;
        let (tx, rx) = std::sync::mpsc::channel();
        let mut fixture = Fixture::new("running", "build");
        fixture.state.tx = tx;
        let server = Server::http_with_io_timeout(("127.0.0.1", 0), Duration::from_secs(2)).unwrap();
        let addr = server.server_addr().to_ip().unwrap();

        let post = |payload: Value| {
            let body = serde_json::to_vec(&payload).unwrap();
            let mut client = TcpStream::connect(addr).unwrap();
            write!(
                client,
                "POST /tok/event HTTP/1.1\r\nHost: localhost\r\nContent-Length: {}\r\n\r\n",
                body.len()
            )
            .unwrap();
            client.write_all(&body).unwrap();
            let req = server.recv_timeout(Duration::from_secs(1)).unwrap().unwrap();
            handle_request(req, &fixture.state, "tok", false).unwrap();
        };

        assert!(!fixture.path("job.json").exists());
        post(json!({"kind": "log-batch", "label": "patch:base", "lines": ["line-1", "line-2", "line-3"]}));
        post(json!({"kind": "log", "label": "patch:base", "text": "single-line"}));
        post(json!({"kind": "transfer", "path": "out/images/system.img", "sent_bytes": 10, "total_bytes": 20}));
        post(json!({"kind": "command-started", "label": "patch:base", "command": ["python"]}));
        post(json!({"kind": "space", "peak_work_disk_used_bytes": 4096, "input_logical_bytes": 1024}));

        // None of the noisy events should have persisted job.json.
        assert!(!fixture.path("job.json").exists());

        // Durable phase event MUST save job.json.
        post(json!({"kind": "phase", "label": "patch:base", "status": "running"}));
        assert!(fixture.path("job.json").is_file());

        fixture.state.flush_events();
        let term = fs::read_to_string(fixture.path("terminal.log")).unwrap();
        assert!(term.contains("line-1\nline-2\nline-3\n"));
        assert!(term.contains("single-line\n"));

        let events_text = fs::read_to_string(fixture.path("events.jsonl")).unwrap();
        assert_eq!(events_text.lines().count(), 6);

        let emitted: Vec<String> = rx
            .try_iter()
            .filter_map(|ev| match ev {
                Event::Log(s) => Some(s),
                _ => None,
            })
            .collect();
        assert!(emitted.iter().any(|s| s == "line-1"));
        assert!(emitted.iter().any(|s| s == "line-2"));
        assert!(emitted.iter().any(|s| s == "line-3"));
        assert!(emitted.iter().any(|s| s == "single-line"));
    }

    #[test]
    #[cfg(windows)]
    fn parallel_remove_tree_force_cleans_large_tree_with_readonly_and_system_files() {
        use windows_sys::Win32::Storage::FileSystem::{
            SetFileAttributesW, FILE_ATTRIBUTE_READONLY, FILE_ATTRIBUTE_SYSTEM,
        };
        let mut random = [0u8; 6];
        rand::rng().fill_bytes(&mut random);
        let root = std::env::temp_dir().join(format!("op13-par-rm-{}-{}", std::process::id(), hex(&random)));
        for sub in 0..8 {
            let dir = root.join(format!("d{sub}/nested"));
            fs::create_dir_all(&dir).unwrap();
            for idx in 0..16 {
                let file = dir.join(format!("f{idx}.bin"));
                fs::write(&file, b"payload").unwrap();
                if idx % 3 == 0 {
                    let wide = package::wide_verbatim_path(&file);
                    unsafe {
                        SetFileAttributesW(wide.as_ptr(), FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_SYSTEM);
                    }
                }
            }
        }
        remove_tree_force(&root).unwrap();
        assert!(!root.exists());
    }
}
