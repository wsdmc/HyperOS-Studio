param(
    [string]$Exe = 'E:/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui/app/target/release/op13-desktop.exe',
    [string]$Runtime = 'E:/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui/runtime',
    [string]$RunDirectory,
    [switch]$Resume,
    [int]$MemoryMb = 3072,
    [int]$Cpus = 4,
    [ValidateSet('whpx','tcg','auto')][string]$Accelerator = 'whpx'
)

$ErrorActionPreference = 'Stop'
function Read-Op13Job([string]$Path) {
    $op13Share = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
    $op13Stream = [IO.FileStream]::new($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $op13Share)
    $op13Reader = [IO.StreamReader]::new($op13Stream, [Text.Encoding]::UTF8, $true)
    try { return ($op13Reader.ReadToEnd() | ConvertFrom-Json) }
    finally { $op13Reader.Dispose() }
}
$op13Task = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $RunDirectory) {
    $RunDirectory = Join-Path $op13Task ('validation/rom-full-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
}
$op13Run = [IO.Path]::GetFullPath($RunDirectory)
if (-not $op13Run.StartsWith($op13Task + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Real-ROM validation output must stay inside this isolated task.'
}
New-Item -ItemType Directory -Path $op13Run -Force | Out-Null
$op13Out = Join-Path $op13Run 'output'
$op13Stage = if ($Resume) { 'resume-' + (Get-Date -Format 'yyyyMMdd-HHmmss') } else { 'build' }
$op13Args = @(
    $(if ($Resume) { 'resume' } else { 'build' }),
    '--runtime', $Runtime,
    '--base', 'E:/MIO/OnePlus13-ColorOS17',
    '--donor', 'E:/MIO/MI',
    '--out', $op13Out,
    '--cache', (Join-Path $op13Run 'cache'),
    '--kernel-release', '6.6.118-android15-8-g9bc34d5b0c79-abogki537459655-4k',
    '--accelerator', $Accelerator, '--memory-mb', [string]$MemoryMb, '--cpus', [string]$Cpus
)
$op13Args | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $op13Run ($op13Stage + '-arguments.json')) -Encoding UTF8
$op13QuotedArgs = $op13Args | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }
$op13Watch = [Diagnostics.Stopwatch]::StartNew()
$op13Process = Start-Process -FilePath $Exe -ArgumentList $op13QuotedArgs -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $op13Run ($op13Stage + '-stdout.log')) -RedirectStandardError (Join-Path $op13Run ($op13Stage + '-stderr.log'))
$op13Handle = $op13Process.Handle
[ordered]@{ process_id = $op13Process.Id; exe = [IO.Path]::GetFullPath($Exe); output = $op13Out; started_at = (Get-Date).ToString('o'); action = $op13Stage } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $op13Run ($op13Stage + '-process.json')) -Encoding UTF8
Write-Output "Actual full-ROM shared Rust engine started: $op13Run (PID $($op13Process.Id))"
$op13LastUpdate = -30
while (-not $op13Process.WaitForExit(1000)) {
    if ($op13Watch.Elapsed.TotalSeconds - $op13LastUpdate -ge 30) {
        $op13LastUpdate = $op13Watch.Elapsed.TotalSeconds
        $op13JobPath = Join-Path $op13Out 'job.json'
        $op13Job = if (Test-Path -LiteralPath $op13JobPath -PathType Leaf) {
            try { Read-Op13Job $op13JobPath } catch { $null }
        } else { $null }
        Write-Output "Actual build: $([int]$op13Watch.Elapsed.TotalSeconds)s; status=$($op13Job.status); imported=$($op13Job.imported_bytes); images=$(@($op13Job.transfers.PSObject.Properties | Where-Object Name -Like 'out/images/*.img').Count); allocated_peak=$($op13Job.peak_host_allocated_bytes)"
    }
}
$op13Watch.Stop()
$op13Job = Read-Op13Job (Join-Path $op13Out 'job.json')
$op13Images = @('system', 'system_ext', 'product', 'vendor', 'odm') | ForEach-Object {
    $op13ImagePath = Join-Path $op13Out ('out/images/' + $_ + '.img')
    $op13Image = if (Test-Path -LiteralPath $op13ImagePath -PathType Leaf) { Get-Item -LiteralPath $op13ImagePath } else { $null }
    [ordered]@{ partition = $_; path = $op13ImagePath; bytes = $(if ($op13Image) { $op13Image.Length } else { $null }); acknowledged_bytes = $op13Job.transfers.('out/images/' + $_ + '.img') }
}
$op13Success = $op13Process.ExitCode -eq 0 -and $op13Job.status -eq 'completed' -and $op13Job.guest_finished -eq 'completed' -and @($op13Images | Where-Object { $null -eq $_.bytes -or $_.bytes -le 0 -or $_.bytes -ne $_.acknowledged_bytes }).Count -eq 0 -and $op13Job.cleanup.status -eq 'removed'
$op13Result = [ordered]@{
    success = $op13Success; run = $op13Run; executable = [IO.Path]::GetFullPath($Exe); exit_code = $op13Process.ExitCode; seconds = $op13Watch.Elapsed.TotalSeconds
    base = $op13Job.config.base; donor = $op13Job.config.donor; kernel_release = $op13Job.config.kernel_release
    job_id = $op13Job.job_id; status = $op13Job.status; runtime_build_id = $op13Job.runtime_build_id; accelerator = $op13Job.accelerator
    imported_bytes = $op13Job.imported_bytes; peak_host_allocated_bytes = $op13Job.peak_host_allocated_bytes; peak_host_logical_bytes = $op13Job.peak_host_logical_bytes; peak_guest_work_bytes = $op13Job.peak_guest_work_bytes
    images = @($op13Images); cleanup = $op13Job.cleanup; errors = $op13Job.errors
    scope = 'Actual current 20-stage patch, policy, five EROFS IMG, host complete-transfer ACK, cleanup. Inputs read-only; independent output; no phone, WSL restart, ROM backup, hashes or delivered-image readback.'
}
$op13Result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $op13Run ($op13Stage + '-result.json')) -Encoding UTF8
$op13Result | ConvertTo-Json -Depth 8
if (-not $op13Success) { exit 1 }
