param(
    [string]$Exe = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui\app\target\release\op13-desktop.exe',
    [string]$ReportDirectory = $PSScriptRoot,
    [string]$BaseDirectory,
    [string]$DonorDirectory,
    [switch]$Extended
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) { throw "GUI executable is not built: $Exe" }
$guiSmokeReports = [IO.Path]::GetFullPath($ReportDirectory)
$guiSmokeRun = Join-Path $guiSmokeReports ('gui-framebuffer-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$guiSmokeOutput = Join-Path $guiSmokeRun '中文 空格 输出'
$guiSmokeCache = Join-Path $guiSmokeRun '中文 空格 共享缓存'
New-Item -ItemType Directory -Path $guiSmokeOutput -Force | Out-Null
New-Item -ItemType Directory -Path $guiSmokeCache -Force | Out-Null

# Each process receives a deterministic window and zoom. The product captures its
# real rendered framebuffer without desktop screenshots, foreground activation,
# injected key presses, synthetic task events, or diagnostic/build side effects.
$guiSmokeCases = @(
    [pscustomobject]@{ Name = 'wide100'; Size = '1320x740'; Zoom = '1.0'; Renderer = 'wgpu'; Glass = $true },
    [pscustomobject]@{ Name = 'wide125'; Size = '1320x740'; Zoom = '1.25'; Renderer = 'wgpu'; Glass = $true },
    [pscustomobject]@{ Name = 'compact100'; Size = '820x650'; Zoom = '1.0'; Renderer = 'wgpu'; Glass = $true }
)
if ($Extended) {
    $guiSmokeCases += @(
        [pscustomobject]@{ Name = 'wide150'; Size = '1320x740'; Zoom = '1.5'; Renderer = 'wgpu'; Glass = $true },
        [pscustomobject]@{ Name = 'opaque-glow'; Size = '1320x740'; Zoom = '1.0'; Renderer = 'glow'; Glass = $false }
    )
}

$guiSmokeVariables = @('OP13_UI_CAPTURE_DIR', 'OP13_UI_TEST_SIZE', 'OP13_UI_TEST_ZOOM', 'OP13_UI_RENDERER', 'OP13_UI_SETTINGS_PATH', 'OP13_UI_TEST_BACKGROUND')
$guiSmokePrevious = @{}
foreach ($guiSmokeVariable in $guiSmokeVariables) { $guiSmokePrevious[$guiSmokeVariable] = [Environment]::GetEnvironmentVariable($guiSmokeVariable, 'Process') }
$guiSmokeResults = [Collections.Generic.List[object]]::new()
$guiSmokeFailure = $null
try {
    foreach ($guiSmokeCase in $guiSmokeCases) {
        $guiSmokeCaseDirectory = Join-Path $guiSmokeRun $guiSmokeCase.Name
        New-Item -ItemType Directory -Path $guiSmokeCaseDirectory -Force | Out-Null
        [Environment]::SetEnvironmentVariable('OP13_UI_CAPTURE_DIR', $guiSmokeCaseDirectory, 'Process')
        [Environment]::SetEnvironmentVariable('OP13_UI_TEST_SIZE', $guiSmokeCase.Size, 'Process')
        [Environment]::SetEnvironmentVariable('OP13_UI_TEST_ZOOM', $guiSmokeCase.Zoom, 'Process')
        [Environment]::SetEnvironmentVariable('OP13_UI_RENDERER', $guiSmokeCase.Renderer, 'Process')
        [Environment]::SetEnvironmentVariable('OP13_UI_SETTINGS_PATH', (Join-Path $guiSmokeCaseDirectory 'ui.json'), 'Process')
        [Environment]::SetEnvironmentVariable('OP13_UI_TEST_BACKGROUND', $null, 'Process')
        $guiSmokeArguments = @('gui', '--smoke', '--out', $guiSmokeOutput, '--cache', $guiSmokeCache)
        if ($BaseDirectory) { $guiSmokeArguments += @('--base', $BaseDirectory) }
        if ($DonorDirectory) { $guiSmokeArguments += @('--donor', $DonorDirectory) }
        $guiSmokeArguments = $guiSmokeArguments | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }
        $guiSmokeWatch = [Diagnostics.Stopwatch]::StartNew()
        $guiSmokeProcess = Start-Process -FilePath $Exe -ArgumentList $guiSmokeArguments -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $guiSmokeCaseDirectory 'stdout.log') -RedirectStandardError (Join-Path $guiSmokeCaseDirectory 'stderr.log')
        # Retain the Win32 handle before exit: Windows PowerShell otherwise loses
        # ExitCode when its Process object first opens the handle after shutdown.
        $guiSmokeHandle = $guiSmokeProcess.Handle
        Write-Output "Running actual native GUI: $($guiSmokeCase.Name), $($guiSmokeCase.Renderer), zoom=$($guiSmokeCase.Zoom)"
        while (-not $guiSmokeProcess.WaitForExit(1000) -and $guiSmokeWatch.Elapsed.TotalSeconds -lt 40) {
            if ([int]$guiSmokeWatch.Elapsed.TotalSeconds % 5 -eq 0) { Write-Host "GUI smoke $($guiSmokeCase.Name): $([int]$guiSmokeWatch.Elapsed.TotalSeconds)s" }
        }
        $guiSmokeWatch.Stop()
        if (-not $guiSmokeProcess.HasExited) { throw "Idle GUI failed to self-close: $($guiSmokeCase.Name)" }
        if ($guiSmokeProcess.ExitCode -ne 0) { throw "GUI failed: $($guiSmokeCase.Name), exit=$($guiSmokeProcess.ExitCode). See its stderr.log." }
        $guiSmokeMetadataFiles = @(Get-ChildItem -LiteralPath $guiSmokeCaseDirectory -Filter 'gui-*.json' -File)
        if ($guiSmokeMetadataFiles.Count -eq 0) { throw "No product framebuffer was captured: $($guiSmokeCase.Name)" }
        $guiSmokeFrames = @($guiSmokeMetadataFiles | ForEach-Object {
            $guiSmokeMetadata = Get-Content -Encoding UTF8 -Raw -LiteralPath $_.FullName | ConvertFrom-Json
            $guiSmokePng = [IO.Path]::ChangeExtension($_.FullName, '.png')
            if (-not (Test-Path -LiteralPath $guiSmokePng -PathType Leaf)) { throw "Frame metadata has no PNG: $guiSmokePng" }
            if ($guiSmokeMetadata.state -ne 'idle' -or $guiSmokeMetadata.images_received -ne 0 -or $guiSmokeMetadata.log_rows_received -ne 0) { throw 'Idle smoke unexpectedly ran a task or created fake events' }
            if ([Math]::Abs($guiSmokeMetadata.zoom - [double]$guiSmokeCase.Zoom) -gt 0.01) { throw "Captured zoom differs from requested zoom in $($guiSmokeCase.Name)" }
            if ($guiSmokeMetadata.glass -ne $guiSmokeCase.Glass) { throw "Material mode differs from requested renderer in $($guiSmokeCase.Name)" }
            if ($guiSmokeMetadata.framebuffer_size[0] -lt 500 -or $guiSmokeMetadata.framebuffer_size[1] -lt 400) { throw 'Captured framebuffer dimensions are invalid' }
            $guiSmokeNativeWidth = [double]($guiSmokeCase.Size.Split('x')[0])
            $guiSmokeNativeHeight = [double]($guiSmokeCase.Size.Split('x')[1])
            $guiSmokeExpectedWidth = $guiSmokeNativeWidth * [double]$guiSmokeMetadata.native_pixels_per_point
            $guiSmokeExpectedHeight = $guiSmokeNativeHeight * [double]$guiSmokeMetadata.native_pixels_per_point
            if ([Math]::Abs($guiSmokeMetadata.framebuffer_size[0] - $guiSmokeExpectedWidth) -gt 3 -or [Math]::Abs($guiSmokeMetadata.framebuffer_size[1] - $guiSmokeExpectedHeight) -gt 3) { throw "Zoom changed physical window dimensions in $($guiSmokeCase.Name): actual $($guiSmokeMetadata.framebuffer_size), expected $guiSmokeExpectedWidth x $guiSmokeExpectedHeight" }
            [pscustomobject]@{ png = $guiSmokePng; metadata = $_.FullName; renderer = $guiSmokeMetadata.renderer; glass = $guiSmokeMetadata.glass; framebuffer_size = $guiSmokeMetadata.framebuffer_size; logical_size = $guiSmokeMetadata.logical_size; pixels_per_point = $guiSmokeMetadata.pixels_per_point; native_pixels_per_point = $guiSmokeMetadata.native_pixels_per_point; zoom = $guiSmokeMetadata.zoom }
        })
        $guiSmokeResults.Add([pscustomobject]@{ case = $guiSmokeCase.Name; exit_code = $guiSmokeProcess.ExitCode; elapsed_seconds = [Math]::Round($guiSmokeWatch.Elapsed.TotalSeconds, 3); frames = $guiSmokeFrames })
    }
    if (Test-Path -LiteralPath (Join-Path $guiSmokeOutput 'job.json')) { throw 'Idle smoke created an engine job' }
} catch {
    $guiSmokeFailure = $_.Exception.Message
} finally {
    foreach ($guiSmokeVariable in $guiSmokeVariables) { [Environment]::SetEnvironmentVariable($guiSmokeVariable, $guiSmokePrevious[$guiSmokeVariable], 'Process') }
    $guiSmokeSummary = [ordered]@{
        success = ($null -eq $guiSmokeFailure)
        failure = $guiSmokeFailure
        executable = [IO.Path]::GetFullPath($Exe)
        report_directory = $guiSmokeRun
        output_directory = $guiSmokeOutput
        cases = $guiSmokeResults.ToArray()
        note = 'Actual native render framebuffer and DPI metadata. Idle layout only; no engine task was run. PNGs still require visual inspection before claiming design acceptance.'
    }
    $guiSmokeSummary | ConvertTo-Json -Depth 8 | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $guiSmokeRun 'results.json')
    $guiSmokeSummary | ConvertTo-Json -Depth 8
}
if ($guiSmokeFailure) { throw $guiSmokeFailure }
