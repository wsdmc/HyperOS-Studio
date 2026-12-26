param(
    [string]$Exe = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui\app\target\release\op13-desktop.exe',
    [string]$ReportDirectory = $PSScriptRoot,
    [switch]$LibraryOnly,
    [string]$Size = '1320x740',
    [string]$Zoom = '1.0',
    [switch]$OpenAppearance
)

$ErrorActionPreference = 'Stop'
$guiAppearanceRun = Join-Path ([IO.Path]::GetFullPath($ReportDirectory)) ('gui-appearance-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $guiAppearanceRun -Force | Out-Null
$guiAppearanceSettings = Join-Path $guiAppearanceRun '中文 空格 ui.json'
$guiAppearanceVariables = @('OP13_UI_CAPTURE_DIR', 'OP13_UI_TEST_SIZE', 'OP13_UI_TEST_ZOOM', 'OP13_UI_RENDERER', 'OP13_UI_SETTINGS_PATH', 'OP13_UI_TEST_BACKGROUND', 'OP13_UI_TEST_APPEARANCE')
$guiAppearancePrevious = @{}
foreach ($guiAppearanceVariable in $guiAppearanceVariables) { $guiAppearancePrevious[$guiAppearanceVariable] = [Environment]::GetEnvironmentVariable($guiAppearanceVariable, 'Process') }

Add-Type -AssemblyName System.Drawing
if (-not ('GuiAppearanceNative' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class GuiAppearanceNative {
    public delegate bool EnumCallback(IntPtr window, IntPtr parameter);
    [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct Point { public int X, Y; }
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumCallback callback, IntPtr parameter);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumCallback callback, IntPtr parameter);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr window, int command);
    [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr window, out Rect rectangle);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr window, ref Point point);
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, string lParam);
    [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    public static IntPtr Find(uint id, string fragment) {
        IntPtr result = IntPtr.Zero;
        long largest = 0;
        EnumWindows((window, parameter) => {
            uint owner; GetWindowThreadProcessId(window, out owner);
            StringBuilder title = new StringBuilder(512); GetWindowText(window, title, title.Capacity);
            Rect client; GetClientRect(window, out client);
            StringBuilder name = new StringBuilder(128); GetClassName(window, name, name.Capacity);
            if (owner == id && IsWindowVisible(window) && title.ToString().Contains(fragment)) {
                long area = (long)client.Right * client.Bottom;
                bool main = fragment == "HyperOS 4";
                if ((!main || (client.Right >= 500 && client.Bottom >= 400 && name.ToString() != "#32770")) && area > largest) { result = window; largest = area; }
            }
            return true;
        }, IntPtr.Zero);
        return result;
    }
    public static void Move(IntPtr window, int x, int y) {
        Point point = new Point { X = x, Y = y };
        if (!ClientToScreen(window, ref point)) throw new Exception("ClientToScreen failed");
        if (GetAncestor(WindowFromPoint(point), 2) != window)
            throw new Exception("Pointer target is not the owned test window");
        SetCursorPos(point.X, point.Y);
    }
    public static void Click(IntPtr window, int x, int y) {
        // WM mouse messages were ignored by the actual test window. Use native
        // input only after hit-window ownership is confirmed.
        Point previous; GetCursorPos(out previous);
        IntPtr foreground = GetForegroundWindow();
        try {
            SetForegroundWindow(window);
            System.Threading.Thread.Sleep(120);
            Point point = new Point { X = x, Y = y };
            if (!ClientToScreen(window, ref point)) throw new Exception("ClientToScreen failed");
            SetCursorPos(point.X, point.Y);
            System.Threading.Thread.Sleep(120);
            if (GetAncestor(WindowFromPoint(point), 2) != window)
                throw new Exception("Mouse target is not the owned test window");
            mouse_event(2, 0, 0, 0, UIntPtr.Zero);
            System.Threading.Thread.Sleep(90);
            mouse_event(4, 0, 0, 0, UIntPtr.Zero);
            System.Threading.Thread.Sleep(120);
        } finally {
            SetCursorPos(previous.X, previous.Y);
            if (foreground != IntPtr.Zero && foreground != window) SetForegroundWindow(foreground);
        }
    }
    public static bool ChooseFile(IntPtr dialog, string path) {
        IntPtr filename = IntPtr.Zero;
        int score = -1;
        EnumChildWindows(dialog, (child, parameter) => {
            StringBuilder name = new StringBuilder(128); GetClassName(child, name, name.Capacity);
            if (name.ToString() == "Edit" && IsWindowVisible(child)) {
                int control = GetDlgCtrlID(child);
                int candidate = control == 1148 || control == 1001 ? 2 : 0;
                if (candidate > score) { filename = child; score = candidate; }
            }
            return true;
        }, IntPtr.Zero);
        if (filename == IntPtr.Zero) return false;
        SendMessage(filename, 0xC, IntPtr.Zero, path);
        SendMessage(dialog, 0x111, (IntPtr)1, IntPtr.Zero);
        return true;
    }
    public static void Drag(IntPtr window, int x, int y, int dx, int dy) {
        Point previous; GetCursorPos(out previous);
        IntPtr foreground = GetForegroundWindow();
        bool pressed = false;
        try {
            SetForegroundWindow(window);
            Move(window, x, y);
            System.Threading.Thread.Sleep(120);
            mouse_event(2, 0, 0, 0, UIntPtr.Zero);
            pressed = true;
            for (int step = 1; step <= 12; step++) {
                Move(window, x + dx * step / 12, y + dy * step / 12);
                System.Threading.Thread.Sleep(35);
            }
            mouse_event(4, 0, 0, 0, UIntPtr.Zero);
            pressed = false;
            System.Threading.Thread.Sleep(120);
        } finally {
            if (pressed) mouse_event(4, 0, 0, 0, UIntPtr.Zero);
            SetCursorPos(previous.X, previous.Y);
            if (foreground != IntPtr.Zero && foreground != window) SetForegroundWindow(foreground);
        }
    }
    public static void Wheel(IntPtr window, int x, int y, int delta) {
        Point previous; GetCursorPos(out previous);
        try {
            Move(window, x, y);
            System.Threading.Thread.Sleep(120);
            mouse_event(0x800, 0, 0, unchecked((uint)delta), UIntPtr.Zero);
            System.Threading.Thread.Sleep(200);
        } finally { SetCursorPos(previous.X, previous.Y); }
    }
}
'@
}
[GuiAppearanceNative]::SetThreadDpiAwarenessContext([IntPtr](-4)) | Out-Null
$guiAppearanceOriginalCursor = [GuiAppearanceNative+Point]::new()
[GuiAppearanceNative]::GetCursorPos([ref]$guiAppearanceOriginalCursor) | Out-Null

function Start-GuiAppearance([string]$Stage) {
    $script:guiAppearanceCapture = Join-Path $guiAppearanceRun $Stage
    New-Item -ItemType Directory -Path $script:guiAppearanceCapture -Force | Out-Null
    [Environment]::SetEnvironmentVariable('OP13_UI_CAPTURE_DIR', $script:guiAppearanceCapture, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_SIZE', $Size, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_ZOOM', $Zoom, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_RENDERER', 'wgpu', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_SETTINGS_PATH', $guiAppearanceSettings, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_BACKGROUND', $null, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_APPEARANCE', $(if ($OpenAppearance) { '1' } else { $null }), 'Process')
    $guiAppearanceArgs = @('gui', '--out', (Join-Path $guiAppearanceRun '中文 输出'), '--cache', (Join-Path $guiAppearanceRun '中文 缓存')) | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }
    $guiAppearanceProcess = Start-Process -FilePath $Exe -ArgumentList $guiAppearanceArgs -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $script:guiAppearanceCapture 'stdout.log') -RedirectStandardError (Join-Path $script:guiAppearanceCapture 'stderr.log')
    $guiAppearanceHandle = $guiAppearanceProcess.Handle
    $guiAppearanceWait = [Diagnostics.Stopwatch]::StartNew()
    $guiAppearanceWindow = [IntPtr]::Zero
    while ($guiAppearanceWindow -eq [IntPtr]::Zero -and $guiAppearanceWait.Elapsed.TotalSeconds -lt 15) {
        if ($guiAppearanceProcess.HasExited) { throw "GUI exited: $($guiAppearanceProcess.ExitCode)" }
        $guiAppearanceWindow = [GuiAppearanceNative]::Find([uint32]$guiAppearanceProcess.Id, 'HyperOS 4')
        Start-Sleep -Milliseconds 100
    }
    if ($guiAppearanceWindow -eq [IntPtr]::Zero) { throw 'Appearance GUI window missing' }
    Start-Sleep -Milliseconds 900
    [pscustomobject]@{ Process = $guiAppearanceProcess; Window = $guiAppearanceWindow }
}

function Get-GuiAppearanceGeometry([IntPtr]$Window) {
    $guiAppearanceRect = New-Object GuiAppearanceNative+Rect
    [GuiAppearanceNative]::GetClientRect($Window, [ref]$guiAppearanceRect) | Out-Null
    [pscustomobject]@{ Width = $guiAppearanceRect.Right; Height = $guiAppearanceRect.Bottom; Scale = [GuiAppearanceNative]::GetDpiForWindow($Window) / 96.0 }
}

function Get-GuiAppearanceFrame([IntPtr]$Window, [string]$Stage) {
    $guiAppearanceGeometry = Get-GuiAppearanceGeometry $Window
    $guiAppearanceSince = Get-Date
    [GuiAppearanceNative]::SetWindowPos($Window, [IntPtr]::Zero, 0, 0, $guiAppearanceGeometry.Width - 2, $guiAppearanceGeometry.Height, 0x16) | Out-Null
    Start-Sleep -Milliseconds 250
    [GuiAppearanceNative]::SetWindowPos($Window, [IntPtr]::Zero, 0, 0, $guiAppearanceGeometry.Width, $guiAppearanceGeometry.Height, 0x16) | Out-Null
    $guiAppearanceWait = [Diagnostics.Stopwatch]::StartNew()
    do {
        $guiAppearanceLatest = Get-ChildItem -LiteralPath $script:guiAppearanceCapture -Filter 'gui-*.json' -File | Where-Object { $_.LastWriteTime -gt $guiAppearanceSince } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($guiAppearanceLatest) { break }
        Start-Sleep -Milliseconds 150
    } while ($guiAppearanceWait.Elapsed.TotalSeconds -lt 8)
    if (-not $guiAppearanceLatest) { throw "Framebuffer missing: $Stage" }
    $guiAppearanceMetadata = Get-Content -Encoding UTF8 -Raw -LiteralPath $guiAppearanceLatest.FullName | ConvertFrom-Json
    if ($guiAppearanceMetadata.log_rows_received -ne 0 -or $guiAppearanceMetadata.images_received -ne 0) { throw 'Appearance test unexpectedly started an engine task' }
    [pscustomobject]@{ stage = $Stage; file = [IO.Path]::ChangeExtension($guiAppearanceLatest.FullName, '.png'); metadata = $guiAppearanceLatest.FullName; background = $guiAppearanceMetadata.background; motion = $guiAppearanceMetadata.motion; theme = $guiAppearanceMetadata.theme; crop = $guiAppearanceMetadata.crop; appearance_open = $guiAppearanceMetadata.appearance_open; frames_uploaded = $guiAppearanceMetadata.frames_uploaded; media = $guiAppearanceMetadata.media }
}

function Close-GuiAppearance($Session) {
    [GuiAppearanceNative]::PostMessage($Session.Window, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    if (-not $Session.Process.WaitForExit(10000) -or $Session.Process.ExitCode -ne 0) { throw 'Appearance GUI did not close cleanly' }
}

function Click-GuiAppearanceUi($Session, [double]$X, [double]$Y) {
    $geometry = Get-GuiAppearanceGeometry $Session.Window
    [GuiAppearanceNative]::Click($Session.Window, [int]($X * $geometry.Scale), [int]($Y * $geometry.Scale))
    Start-Sleep -Milliseconds 250
}

function Pick-GuiAppearance($Session, [string]$Path, [string]$Stage) {
    # Coordinates are local UI points in the verified centered 790x sheet. The
    # main handle is selected by process, dimensions and class, not title alone.
    Click-GuiAppearanceUi $Session 820 198
    $wait = [Diagnostics.Stopwatch]::StartNew()
    $dialog = [IntPtr]::Zero
    while ($dialog -eq [IntPtr]::Zero -and $wait.Elapsed.TotalSeconds -lt 8) {
        $dialog = [GuiAppearanceNative]::Find([uint32]$Session.Process.Id, '选择全景壁纸')
        Start-Sleep -Milliseconds 100
    }
    if ($dialog -eq [IntPtr]::Zero) { throw "Actual wallpaper picker did not open: $Stage" }
    if (-not [GuiAppearanceNative]::ChooseFile($dialog, $Path)) { throw "Wallpaper picker filename field missing: $Stage" }
    Start-Sleep -Milliseconds 1800
    Get-GuiAppearanceFrame $Session.Window $Stage
}

if ($LibraryOnly) { return }

$guiAppearanceFrames = [Collections.Generic.List[object]]::new()
$guiAppearanceFailure = $null
try {
    # A local JPG fixture exercises real decoding and aspect-cover, never network assets.
    $guiAppearanceFixture = Join-Path $guiAppearanceRun '自定义背景.jpg'
    $guiAppearanceLongFolder = Join-Path $guiAppearanceRun ('中文 长路径 ' + ('a' * 58))
    $guiAppearanceLongFolder = Join-Path $guiAppearanceLongFolder ('背景 文件夹 ' + ('b' * 58))
    $guiAppearanceLongFolder = Join-Path $guiAppearanceLongFolder ('本地 素材 ' + ('c' * 58))
    $guiAppearancePicture = Join-Path $guiAppearanceLongFolder '中文 空格 自定义背景.jpg'
    $guiAppearanceBitmap = [Drawing.Bitmap]::new(1600, 900)
    $guiAppearanceGraphics = [Drawing.Graphics]::FromImage($guiAppearanceBitmap)
    $guiAppearanceBrush = [Drawing.Drawing2D.LinearGradientBrush]::new([Drawing.Rectangle]::new(0, 0, 1600, 900), [Drawing.Color]::FromArgb(173, 228, 210), [Drawing.Color]::FromArgb(235, 210, 246), 25.0)
    $guiAppearanceGraphics.FillRectangle($guiAppearanceBrush, 0, 0, 1600, 900)
    $guiAppearanceBitmap.Save($guiAppearanceFixture, [Drawing.Imaging.ImageFormat]::Jpeg)
    $guiAppearanceBrush.Dispose(); $guiAppearanceGraphics.Dispose(); $guiAppearanceBitmap.Dispose()
    [IO.Directory]::CreateDirectory('\\?\' + $guiAppearanceLongFolder) | Out-Null
    [IO.File]::Copy($guiAppearanceFixture, '\\?\' + $guiAppearancePicture)
    $guiAppearanceSession = Start-GuiAppearance 'first'
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'default'))
    $guiAppearanceGeometry = Get-GuiAppearanceGeometry $guiAppearanceSession.Window
    $guiAppearanceGeometry | ConvertTo-Json -Compress | Write-Output
    [GuiAppearanceNative]::Click($guiAppearanceSession.Window, [int]($guiAppearanceGeometry.Width - 40 * $guiAppearanceGeometry.Scale), [int](77 * $guiAppearanceGeometry.Scale))
    Start-Sleep -Milliseconds 350
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'appearance-panel'))
    $guiAppearanceFrames.Add((Pick-GuiAppearance $guiAppearanceSession $guiAppearancePicture 'custom-jpg'))
    $guiAppearanceStored = Get-Content -Encoding UTF8 -Raw -LiteralPath $guiAppearanceSettings | ConvertFrom-Json
    if ($guiAppearanceStored.light.path.Replace('\\?\', '') -ne $guiAppearancePicture) { throw 'Custom background selection was not persisted' }
    Click-GuiAppearanceUi $guiAppearanceSession 340 497
    [GuiAppearanceNative]::Drag($guiAppearanceSession.Window, [int](470 * $guiAppearanceGeometry.Scale), [int](315 * $guiAppearanceGeometry.Scale), [int](45 * $guiAppearanceGeometry.Scale), [int](25 * $guiAppearanceGeometry.Scale))
    Start-Sleep -Milliseconds 700
    $guiAppearanceCrop = Get-GuiAppearanceFrame $guiAppearanceSession.Window 'crop-preview'
    $guiAppearanceFrames.Add($guiAppearanceCrop)
    if ($guiAppearanceCrop.crop.zoom -le 1.05 -or ([Math]::Abs($guiAppearanceCrop.crop.x) + [Math]::Abs($guiAppearanceCrop.crop.y)) -lt 0.05) { throw 'Actual crop controls did not change composition' }
    Click-GuiAppearanceUi $guiAppearanceSession 380 109
    Start-Sleep -Milliseconds 1000
    $guiAppearanceDark = Get-GuiAppearanceFrame $guiAppearanceSession.Window 'dark-theme'
    $guiAppearanceFrames.Add($guiAppearanceDark)
    if ($guiAppearanceDark.theme -ne 'dark' -or $null -ne $guiAppearanceDark.background) { throw 'Dark theme did not select its separate built-in wallpaper' }
    Click-GuiAppearanceUi $guiAppearanceSession 324 109
    Start-Sleep -Milliseconds 1200
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'light-theme-restored'))
    Click-GuiAppearanceUi $guiAppearanceSession 1034 66
    Close-GuiAppearance $guiAppearanceSession
    $guiAppearanceSession = Start-GuiAppearance 'restarted'
    $guiAppearanceRestored = Get-GuiAppearanceFrame $guiAppearanceSession.Window 'persisted-jpg'
    $guiAppearanceFrames.Add($guiAppearanceRestored)
    if ($guiAppearanceRestored.background.Replace('\\?\', '') -ne $guiAppearancePicture) { throw 'Restart lost the selected custom background' }
    if ([Math]::Abs($guiAppearanceRestored.crop.zoom - $guiAppearanceCrop.crop.zoom) -gt 0.01 -or [Math]::Abs($guiAppearanceRestored.crop.x - $guiAppearanceCrop.crop.x) -gt 0.01) { throw 'Restart lost crop composition' }
    $guiAppearanceGeometry = Get-GuiAppearanceGeometry $guiAppearanceSession.Window
    # Sweep the source-card rim at 60 Hz using messages addressed only to this process.
    for ($guiAppearanceStep = 0; $guiAppearanceStep -le 40; $guiAppearanceStep++) {
        [GuiAppearanceNative]::Move($guiAppearanceSession.Window, [int]((26 + $guiAppearanceStep * 7.5) * $guiAppearanceGeometry.Scale), [int](101 * $guiAppearanceGeometry.Scale))
        Start-Sleep -Milliseconds 16
    }
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'hover-rim'))
    [GuiAppearanceNative]::Move($guiAppearanceSession.Window, [int](200 * $guiAppearanceGeometry.Scale), [int](340 * $guiAppearanceGeometry.Scale))
    Start-Sleep -Milliseconds 250
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'hover-center'))
    [GuiAppearanceNative]::SendMessage($guiAppearanceSession.Window, 0x2A3, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    Start-Sleep -Milliseconds 650
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'hover-faded'))
    [GuiAppearanceNative]::Click($guiAppearanceSession.Window, [int]($guiAppearanceGeometry.Width - 40 * $guiAppearanceGeometry.Scale), [int](77 * $guiAppearanceGeometry.Scale))
    Start-Sleep -Milliseconds 250
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'reopened-appearance'))
    Click-GuiAppearanceUi $guiAppearanceSession 916 198
    Start-Sleep -Milliseconds 700
    $guiAppearanceFrames.Add((Get-GuiAppearanceFrame $guiAppearanceSession.Window 'restored-default'))
    $guiAppearanceStored = Get-Content -Encoding UTF8 -Raw -LiteralPath $guiAppearanceSettings | ConvertFrom-Json
    if ($null -ne $guiAppearanceStored.light.path) { throw 'Restore built-in background did not persist' }
    Close-GuiAppearance $guiAppearanceSession
} catch {
    $guiAppearanceFailure = $_.Exception.Message
} finally {
    [GuiAppearanceNative]::SetCursorPos($guiAppearanceOriginalCursor.X, $guiAppearanceOriginalCursor.Y) | Out-Null
    if ($guiAppearanceSession -and -not $guiAppearanceSession.Process.HasExited) {
        [GuiAppearanceNative]::PostMessage($guiAppearanceSession.Window, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
        if (-not $guiAppearanceSession.Process.WaitForExit(3000)) { Stop-Process -Id $guiAppearanceSession.Process.Id }
    }
    foreach ($guiAppearanceVariable in $guiAppearanceVariables) { [Environment]::SetEnvironmentVariable($guiAppearanceVariable, $guiAppearancePrevious[$guiAppearanceVariable], 'Process') }
    $guiAppearanceResult = [ordered]@{ success = ($null -eq $guiAppearanceFailure); failure = $guiAppearanceFailure; frames = $guiAppearanceFrames.ToArray(); settings = $guiAppearanceSettings; custom_image_path = $guiAppearancePicture; custom_path_length = $guiAppearancePicture.Length; note = 'Actual native picker and mouse input guarded by owned-window hit testing, local JPG decode from a Chinese/spaced path over 260 characters, crop drag/zoom, separate theme wallpaper slots, restart persistence, neutral pointer light, and built-in restore. Original cursor/foreground restored; no synthetic engine events. PNGs require visual inspection.' }
    $guiAppearanceResult | ConvertTo-Json -Depth 8 | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $guiAppearanceRun 'results.json')
    $guiAppearanceResult | ConvertTo-Json -Depth 8
}
if ($guiAppearanceFailure) { throw $guiAppearanceFailure }
