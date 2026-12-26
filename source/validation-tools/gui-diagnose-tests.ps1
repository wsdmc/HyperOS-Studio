param(
    [string]$Exe = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui\app\target\release\op13-desktop.exe',
    [string]$Runtime = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui\runtime',
    [string]$ReportDirectory = $PSScriptRoot,
    [int]$TimeoutSeconds = 600,
    [switch]$CancelAndResume
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) { throw "GUI executable is not built: $Exe" }
if ($Runtime -and -not (Test-Path -LiteralPath (Join-Path $Runtime 'manifest.json') -PathType Leaf)) {
    throw "Development runtime has no manifest: $Runtime"
}

$guiDiagReports = [IO.Path]::GetFullPath($ReportDirectory)
New-Item -ItemType Directory -Path $guiDiagReports -Force | Out-Null
$guiDiagMode = if ($CancelAndResume) { 'cancel-resume' } else { 'complete' }
$guiDiagRun = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$guiDiagPrefix = "gui-diagnose-$guiDiagMode-$guiDiagRun"
$guiDiagProject = Join-Path $guiDiagReports "gui diagnostic 中文 空格\$guiDiagPrefix"
$guiDiagOutput = Join-Path $guiDiagProject '任务输出'
$guiDiagCache = Join-Path $guiDiagProject '共享缓存'
New-Item -ItemType Directory -Path $guiDiagOutput -Force | Out-Null
New-Item -ItemType Directory -Path $guiDiagCache -Force | Out-Null
$guiDiagFramebuffer = Join-Path $guiDiagReports "$guiDiagPrefix-framebuffer"
New-Item -ItemType Directory -Path $guiDiagFramebuffer -Force | Out-Null
$guiDiagVariables = @('OP13_UI_CAPTURE_DIR', 'OP13_UI_TEST_SIZE', 'OP13_UI_TEST_ZOOM', 'OP13_UI_RENDERER', 'OP13_UI_SETTINGS_PATH', 'OP13_UI_TEST_BACKGROUND', 'OP13_UI_TEST_APPEARANCE')
$guiDiagPrevious = @{}
foreach ($guiDiagVariable in $guiDiagVariables) { $guiDiagPrevious[$guiDiagVariable] = [Environment]::GetEnvironmentVariable($guiDiagVariable, 'Process') }

Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
if (-not ('GuiDiagnoseNative' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class GuiDiagnoseNative {
    public delegate bool EnumWindowsCallback(IntPtr window, IntPtr parameter);
    [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct Point { public int X, Y; }
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsCallback callback, IntPtr parameter);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr window, out Rect rectangle);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr window, ref Point point);
    [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    public static IntPtr FindWindowForProcess(uint id) {
        IntPtr result = IntPtr.Zero;
        long largest = 0;
        EnumWindows((window, parameter) => {
            uint owner;
            GetWindowThreadProcessId(window, out owner);
            StringBuilder title = new StringBuilder(512);
            StringBuilder name = new StringBuilder(128); GetClassName(window, name, name.Capacity);
            Rect client; GetClientRect(window, out client);
            GetWindowText(window, title, title.Capacity);
            long area = (long)client.Right * client.Bottom;
            if (owner == id && IsWindowVisible(window) && title.ToString().Contains("HyperOS")
                && name.ToString() != "#32770" && client.Right >= 500 && client.Bottom >= 400 && area > largest)
            { result = window; largest = area; }
            return true;
        }, IntPtr.Zero);
        return result;
    }
    public static void Click(IntPtr window, int x, int y) {
        Point previous; GetCursorPos(out previous);
        IntPtr foreground = GetForegroundWindow();
        bool pressed = false;
        try {
            SetForegroundWindow(window);
            System.Threading.Thread.Sleep(120);
            Point target = new Point { X = x, Y = y };
            if (!ClientToScreen(window, ref target)) throw new Exception("ClientToScreen failed");
            SetCursorPos(target.X, target.Y);
            System.Threading.Thread.Sleep(120);
            if (GetAncestor(WindowFromPoint(target), 2) != window)
                throw new Exception("Mouse target is not the owned diagnostic test window");
            mouse_event(2, 0, 0, 0, UIntPtr.Zero);
            pressed = true;
            System.Threading.Thread.Sleep(90);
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
        IntPtr foreground = GetForegroundWindow();
        try {
            SetForegroundWindow(window);
            Point target = new Point { X = x, Y = y };
            if (!ClientToScreen(window, ref target)) throw new Exception("ClientToScreen failed");
            SetCursorPos(target.X, target.Y);
            System.Threading.Thread.Sleep(120);
            if (GetAncestor(WindowFromPoint(target), 2) != window)
                throw new Exception("Wheel target is not the owned diagnostic test window");
            mouse_event(0x800, 0, 0, unchecked((uint)delta), UIntPtr.Zero);
            System.Threading.Thread.Sleep(200);
        } finally {
            SetCursorPos(previous.X, previous.Y);
            if (foreground != IntPtr.Zero && foreground != window) SetForegroundWindow(foreground);
        }
    }
}
'@
}
[GuiDiagnoseNative]::SetThreadDpiAwarenessContext([IntPtr](-4)) | Out-Null
$guiDiagCaptures = [Collections.Generic.List[object]]::new()
$guiDiagProcesses = [Collections.Generic.List[object]]::new()
$guiDiagWatch = [Diagnostics.Stopwatch]::StartNew()

function Get-GuiDiagGeometry([IntPtr]$Window) {
    $guiDiagRect = New-Object GuiDiagnoseNative+Rect
    $guiDiagOrigin = New-Object GuiDiagnoseNative+Point
    if (-not [GuiDiagnoseNative]::GetClientRect($Window, [ref]$guiDiagRect)) { throw 'GetClientRect failed' }
    if (-not [GuiDiagnoseNative]::ClientToScreen($Window, [ref]$guiDiagOrigin)) { throw 'ClientToScreen failed' }
    [pscustomobject]@{
        X = $guiDiagOrigin.X; Y = $guiDiagOrigin.Y
        Width = $guiDiagRect.Right - $guiDiagRect.Left
        Height = $guiDiagRect.Bottom - $guiDiagRect.Top
        Scale = [GuiDiagnoseNative]::GetDpiForWindow($Window) / 96.0
    }
}

function Save-GuiDiagCapture([IntPtr]$Window, [string]$Stage) {
    $guiDiagGeometry = Get-GuiDiagGeometry $Window
    $guiDiagStageStarted = Get-Date
    # The product records the actual render framebuffer whenever state changes.
    # Briefly resize and restore to request fresh evidence even for dialog/log
    # stages whose underlying engine state has stayed the same.
    [GuiDiagnoseNative]::SetWindowPos($Window, [IntPtr]::Zero, 0, 0, $guiDiagGeometry.Width - 2, $guiDiagGeometry.Height, 0x16) | Out-Null
    Start-Sleep -Milliseconds 350
    [GuiDiagnoseNative]::SetWindowPos($Window, [IntPtr]::Zero, 0, 0, $guiDiagGeometry.Width, $guiDiagGeometry.Height, 0x16) | Out-Null
    $guiDiagCaptureWait = [Diagnostics.Stopwatch]::StartNew()
    $guiDiagNewFrame = $null
    while ($guiDiagCaptureWait.Elapsed.TotalSeconds -lt 7) {
        $guiDiagNewFrame = Get-ChildItem -LiteralPath $script:guiDiagCaptureDirectory -Filter 'gui-*.json' -File | Where-Object { $_.LastWriteTime -gt $guiDiagStageStarted } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($guiDiagNewFrame) { break }
        Start-Sleep -Milliseconds 150
    }
    if (-not $guiDiagNewFrame) { throw "No actual product framebuffer arrived for stage $Stage" }
    $guiDiagFrame = Get-Content -Encoding UTF8 -Raw -LiteralPath $guiDiagNewFrame.FullName | ConvertFrom-Json
    $guiDiagCaptures.Add([pscustomobject]@{ stage = $Stage; file = [IO.Path]::ChangeExtension($guiDiagNewFrame.FullName, '.png'); metadata = $guiDiagNewFrame.FullName; width = $guiDiagFrame.framebuffer_size[0]; height = $guiDiagFrame.framebuffer_size[1]; dpi_scale = $guiDiagFrame.pixels_per_point; zoom = $guiDiagFrame.zoom; state = $guiDiagFrame.state; image_count = $guiDiagFrame.images_received; log_rows = $guiDiagFrame.log_rows_received })
    Write-Output "Captured actual product framebuffer: $Stage ($($guiDiagFrame.state), $($guiDiagFrame.log_rows_received) log rows)"
}

function Start-GuiDiagWindow([string]$Stage) {
    $script:guiDiagCaptureDirectory = Join-Path $guiDiagFramebuffer $Stage
    New-Item -ItemType Directory -Path $script:guiDiagCaptureDirectory -Force | Out-Null
    [Environment]::SetEnvironmentVariable('OP13_UI_CAPTURE_DIR', $script:guiDiagCaptureDirectory, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_SIZE', '1320x740', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_ZOOM', '1.0', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_RENDERER', 'wgpu', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_SETTINGS_PATH', (Join-Path $guiDiagProject 'ui.json'), 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_BACKGROUND', $null, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_APPEARANCE', $null, 'Process')
    $guiDiagArguments = @('gui', '--out', $guiDiagOutput, '--cache', $guiDiagCache, '--accelerator', 'tcg', '--memory-mb', '2048', '--cpus', '2')
    if ($Runtime) { $guiDiagArguments += @('--runtime', $Runtime) }
    $guiDiagArguments = $guiDiagArguments | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }
    $guiDiagStdout = Join-Path $guiDiagReports "$guiDiagPrefix-$Stage-stdout.log"
    $guiDiagStderr = Join-Path $guiDiagReports "$guiDiagPrefix-$Stage-stderr.log"
    $guiDiagProcess = Start-Process -FilePath $Exe -ArgumentList $guiDiagArguments -WindowStyle Hidden -PassThru -RedirectStandardOutput $guiDiagStdout -RedirectStandardError $guiDiagStderr
    $guiDiagProcessHandle = $guiDiagProcess.Handle
    $guiDiagProcesses.Add($guiDiagProcess)
    $guiDiagStarted = [Diagnostics.Stopwatch]::StartNew()
    $guiDiagWindow = [IntPtr]::Zero
    while ($guiDiagWindow -eq [IntPtr]::Zero -and $guiDiagStarted.Elapsed.TotalSeconds -lt 15) {
        if ($guiDiagProcess.HasExited) { throw "GUI exited before displaying a window: $($guiDiagProcess.ExitCode)" }
        $guiDiagWindow = [GuiDiagnoseNative]::FindWindowForProcess([uint32]$guiDiagProcess.Id)
        if ($guiDiagWindow -eq [IntPtr]::Zero) { Start-Sleep -Milliseconds 100 }
    }
    if ($guiDiagWindow -eq [IntPtr]::Zero) { throw 'Native GUI window was not found' }
    Start-Sleep -Milliseconds 500
    [pscustomobject]@{ Process = $guiDiagProcess; Window = $guiDiagWindow }
}

function Click-GuiDiagAction([IntPtr]$Window, [string]$Action) {
    $guiDiagGeometry = Get-GuiDiagGeometry $Window
    $guiDiagOffset = switch ($Action) { 'diagnose' { 351 }; 'resume' { 235 }; default { throw "Unknown GUI action: $Action" } }
    # The wide action bar is anchored at the client bottom with logical-point button widths.
    $guiDiagX = [int]($guiDiagGeometry.Width - $guiDiagOffset * $guiDiagGeometry.Scale)
    $guiDiagY = [int]($guiDiagGeometry.Height - 31 * $guiDiagGeometry.Scale)
    [GuiDiagnoseNative]::Click($Window, $guiDiagX, $guiDiagY)
    Write-Output "Clicked real GUI action: $Action ($guiDiagX, $guiDiagY)"
}

function Read-GuiDiagJob {
    $guiDiagJobPath = Join-Path $guiDiagOutput 'job.json'
    if (-not (Test-Path -LiteralPath $guiDiagJobPath -PathType Leaf)) { return $null }
    try { Get-Content -Encoding UTF8 -Raw -LiteralPath $guiDiagJobPath | ConvertFrom-Json } catch { $null }
}

function Wait-GuiDiagJob([Diagnostics.Process]$Process, [string]$Goal) {
    $guiDiagLastStatus = ''
    while ($guiDiagWatch.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
        $guiDiagJob = Read-GuiDiagJob
        if ($guiDiagJob) {
            $guiDiagStatus = "$($guiDiagJob.status)/ready=$($guiDiagJob.guest_ready)"
            if ($guiDiagStatus -ne $guiDiagLastStatus) { Write-Host "Actual engine job: $guiDiagStatus"; $guiDiagLastStatus = $guiDiagStatus }
            if ($Goal -eq 'created') { return $guiDiagJob }
            if ($Goal -eq 'ready' -and $guiDiagJob.guest_ready -and $guiDiagJob.status -eq 'running') { return $guiDiagJob }
            if ($Goal -eq 'finished' -and ($guiDiagJob.status -in @('cancelled', 'failed') -or ($guiDiagJob.status -eq 'completed' -and $guiDiagJob.cleanup.status -eq 'removed'))) { return $guiDiagJob }
            if ($Goal -ne 'finished' -and $guiDiagJob.status -in @('completed', 'cancelled', 'failed')) { throw "Job ended before required stage '$Goal': $($guiDiagJob.status)" }
        }
        if ($Process.HasExited) { throw "GUI exited while waiting for '$Goal': $($Process.ExitCode)" }
        Start-Sleep -Milliseconds 200
    }
    throw "GUI diagnostic exceeded $TimeoutSeconds seconds while waiting for '$Goal'"
}

function Close-GuiDiagIdle($Session) {
    [GuiDiagnoseNative]::PostMessage($Session.Window, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    if (-not $Session.Process.WaitForExit(12000)) { throw 'Completed GUI did not close through normal WM_CLOSE' }
    if ($Session.Process.ExitCode -ne 0) { throw "GUI process failed: $($Session.Process.ExitCode)" }
}

$guiDiagFailure = $null
$guiDiagCancelled = $null
$guiDiagFinal = $null
try {
    $guiDiagSession = Start-GuiDiagWindow 'first'
    Save-GuiDiagCapture $guiDiagSession.Window 'idle'
    Click-GuiDiagAction $guiDiagSession.Window 'diagnose'
    $guiDiagCreated = Wait-GuiDiagJob $guiDiagSession.Process 'created'
    if ($guiDiagCreated.action -ne 'diagnose') { throw 'GUI Diagnose button started an incorrect engine action' }
    Save-GuiDiagCapture $guiDiagSession.Window 'running'
    if ($CancelAndResume) {
        $guiDiagReady = Wait-GuiDiagJob $guiDiagSession.Process 'ready'
        [GuiDiagnoseNative]::PostMessage($guiDiagSession.Window, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
        Start-Sleep -Milliseconds 350
        if ($guiDiagSession.Process.HasExited) { throw 'Active GUI closed without protecting the running worker' }
        Save-GuiDiagCapture $guiDiagSession.Window 'close-protected'
        $guiDiagGeometry = Get-GuiDiagGeometry $guiDiagSession.Window
        # The observed modal button centre is 70 logical points below the client
        # midpoint. The earlier +43 target was above the button after its layout
        # gained more vertical spacing and never requested cancellation.
        [GuiDiagnoseNative]::Click($guiDiagSession.Window, [int]($guiDiagGeometry.Width / 2 + 60 * $guiDiagGeometry.Scale), [int]($guiDiagGeometry.Height / 2 + 70 * $guiDiagGeometry.Scale))
        Write-Output 'Clicked actual cancel-and-close dialog button'
        $guiDiagClosing = [Diagnostics.Stopwatch]::StartNew()
        while (-not $guiDiagSession.Process.WaitForExit(5000) -and $guiDiagClosing.Elapsed.TotalSeconds -lt 110) {
            Write-Host "Waiting for actual cancellation and worker exit: $([int]$guiDiagClosing.Elapsed.TotalSeconds)s"
        }
        if (-not $guiDiagSession.Process.HasExited) { throw 'Cancel-and-close did not await and finish the actual engine within 110 seconds' }
        if ($guiDiagSession.Process.ExitCode -ne 0) { throw "Cancelled GUI process failed: $($guiDiagSession.Process.ExitCode)" }
        $guiDiagCancelled = Read-GuiDiagJob
        if ($guiDiagCancelled.status -ne 'cancelled') { throw "Expected genuinely cancelled diagnostic job, got $($guiDiagCancelled.status)" }
        if (-not (Test-Path -LiteralPath (Join-Path $guiDiagOutput 'runtime/work.qcow2') -PathType Leaf)) { throw 'Cancelled job did not retain its owned work disk for resume' }
        $guiDiagSession = Start-GuiDiagWindow 'resumed'
        Save-GuiDiagCapture $guiDiagSession.Window 'resume-ready'
        Click-GuiDiagAction $guiDiagSession.Window 'resume'
        $guiDiagResumeStart = [Diagnostics.Stopwatch]::StartNew()
        do {
            Start-Sleep -Milliseconds 200
            $guiDiagResuming = Read-GuiDiagJob
            if ($guiDiagSession.Process.HasExited) { throw 'Resumed GUI unexpectedly exited' }
        } while ($guiDiagResuming.status -eq 'cancelled' -and $guiDiagResumeStart.Elapsed.TotalSeconds -lt 15)
        if ($guiDiagResuming.status -eq 'cancelled') { throw 'Resume button did not enter shared engine' }
        Save-GuiDiagCapture $guiDiagSession.Window 'resuming'
    }
    $guiDiagFinal = Wait-GuiDiagJob $guiDiagSession.Process 'finished'
    Start-Sleep -Milliseconds 800
    Save-GuiDiagCapture $guiDiagSession.Window 'finished'
    Save-GuiDiagCapture $guiDiagSession.Window 'logs'
    Close-GuiDiagIdle $guiDiagSession
    $guiDiagFinal = Read-GuiDiagJob
    if ($guiDiagFinal.status -ne 'completed' -or $guiDiagFinal.action -ne 'diagnose' -or $guiDiagFinal.guest_finished -ne 'completed') {
        throw "Real GUI diagnostic failed: status=$($guiDiagFinal.status), guest=$($guiDiagFinal.guest_finished)"
    }
    if ($guiDiagFinal.cleanup.status -ne 'removed' -or (Test-Path -LiteralPath (Join-Path $guiDiagOutput 'runtime'))) {
        throw 'Successful diagnostic did not clean its owned temporary disk'
    }
    if ((Get-ChildItem -LiteralPath $guiDiagOutput -Filter '*.img' -File -Recurse).Count -ne 0) { throw 'Diagnostic unexpectedly produced partition IMG files' }
    $guiDiagTerminal = Get-Content -Encoding UTF8 -Raw -LiteralPath (Join-Path $guiDiagOutput 'terminal.log')
    if (-not $guiDiagTerminal.Contains('内置环境诊断已通过')) { throw 'Full engine log lacks real diagnostic success' }
} catch {
    $guiDiagFailure = $_.Exception.Message
    Write-Output "GUI diagnostic test failed: $guiDiagFailure"
} finally {
    foreach ($guiDiagVariable in $guiDiagVariables) { [Environment]::SetEnvironmentVariable($guiDiagVariable, $guiDiagPrevious[$guiDiagVariable], 'Process') }
    $guiDiagWatch.Stop()
    $guiDiagSummary = [ordered]@{
        executable = [IO.Path]::GetFullPath($Exe)
        runtime = $Runtime
        mode = $guiDiagMode
        output_directory = $guiDiagOutput
        elapsed_seconds = [Math]::Round($guiDiagWatch.Elapsed.TotalSeconds, 3)
        success = ($null -eq $guiDiagFailure)
        failure = $guiDiagFailure
        cancelled_job_status = $(if ($guiDiagCancelled) { $guiDiagCancelled.status } else { $null })
        final_job_status = $(if ($guiDiagFinal) { $guiDiagFinal.status } else { $null })
        final_guest_status = $(if ($guiDiagFinal) { $guiDiagFinal.guest_finished } else { $null })
        cleanup = $(if ($guiDiagFinal) { $guiDiagFinal.cleanup } else { $null })
        captures = $guiDiagCaptures.ToArray()
        processes = @($guiDiagProcesses | ForEach-Object { @{ id = $_.Id; exited = $_.HasExited; exit_code = $(if ($_.HasExited) { $_.ExitCode } else { $null }) } })
        note = 'Actual native GUI button calls the shared Rust engine and bundled guest diagnostic. No synthetic engine events, fake tasks, production ROM writes or image readback. Screenshots require visual inspection for rendered outcome and 0 / 5 image cards.'
    }
    $guiDiagSummary | ConvertTo-Json -Depth 8 | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $guiDiagReports "$guiDiagPrefix-results.json")
    $guiDiagSummary | ConvertTo-Json -Depth 8
}
if ($guiDiagFailure) { throw $guiDiagFailure }
