param(
    [string]$Exe = 'E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop/HyperOS Studio.exe',
    [string]$RunDirectory,
    [string]$ExpectedRuntime = 'op13-rust-runtime-20261116-zstd-guest-06'
)
$ErrorActionPreference = 'Stop'
$op13TaskRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $RunDirectory) { $RunDirectory = Join-Path $op13TaskRoot ('validation/portable-中文 空格 🫧-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
$op13Run = [IO.Path]::GetFullPath($RunDirectory)
if (-not $op13Run.StartsWith($op13TaskRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Portable verification must use this isolated validation directory.' }
if (Test-Path -LiteralPath $op13Run) { throw 'Portable verification output already exists; use a fresh path.' }
New-Item -ItemType Directory -Path $op13Run | Out-Null
$op13Portable = Join-Path $op13Run '澎湃 Studio 🫧.exe'
Copy-Item -LiteralPath $Exe -Destination $op13Portable
$op13Cache = Join-Path $op13Run '共享 缓存 中文 🫧'
$op13Rows = [Collections.Generic.List[object]]::new()
$op13Previous = @{}
foreach ($op13Var in @('PATH','OP13_RUNTIME','JAVA_HOME','ANDROID_NDK_HOME','PYTHONHOME','PYTHONPATH')) {
    $op13Previous[$op13Var] = [Environment]::GetEnvironmentVariable($op13Var, 'Process')
    [Environment]::SetEnvironmentVariable($op13Var, $null, 'Process')
}
function Invoke-Op13Portable([string]$Name, [string[]]$Arguments, [int]$Expected = 0) {
    $op13ArgsPath = Join-Path $op13Run ($Name + '-arguments.json')
    [IO.File]::WriteAllText($op13ArgsPath, ($Arguments | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $op13QuotedArgs = $Arguments | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }
    $op13Watch = [Diagnostics.Stopwatch]::StartNew()
    $op13Process = Start-Process -FilePath $op13Portable -ArgumentList $op13QuotedArgs -WorkingDirectory $op13Run -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $op13Run ($Name + '-stdout.log')) -RedirectStandardError (Join-Path $op13Run ($Name + '-stderr.log'))
    $op13Handle = $op13Process.Handle
    while (-not $op13Process.WaitForExit(1000)) {
        if ($op13Watch.Elapsed.TotalSeconds -gt 300) { throw ('Portable command timed out: ' + $Name) }
        if ([int]$op13Watch.Elapsed.TotalSeconds % 30 -eq 0) { Write-Output ('Portable ' + $Name + ': ' + [int]$op13Watch.Elapsed.TotalSeconds + 's') }
    }
    $op13Watch.Stop()
    $op13Row = [ordered]@{name=$Name; exit_code=$op13Process.ExitCode; expected_exit_code=$Expected; seconds=$op13Watch.Elapsed.TotalSeconds; arguments=$Arguments; passed=($op13Process.ExitCode -eq $Expected)}
    $op13Rows.Add([pscustomobject]$op13Row)
    [IO.File]::WriteAllText((Join-Path $op13Run 'commands.json'), ($op13Rows | ConvertTo-Json -Depth 7), [Text.UTF8Encoding]::new($false))
    Write-Output ('Portable ' + $Name + ' exit=' + $op13Process.ExitCode + ' seconds=' + [math]::Round($op13Watch.Elapsed.TotalSeconds, 3))
    if (-not $op13Row.passed) { throw ('Portable command failed: ' + $Name) }
}
function Read-Op13PortableJob([string]$Output) {
    $op13Job = Get-Content -LiteralPath (Join-Path $Output 'job.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($op13Job.status -ne 'completed' -or $op13Job.guest_finished -ne 'completed' -or $op13Job.cleanup.status -ne 'removed') { throw ('Portable real guest did not complete and clean: ' + $Output) }
    if (Test-Path -LiteralPath (Join-Path $Output 'runtime/work.qcow2')) { throw 'Completed portable diagnostic left its work disk.' }
    return [ordered]@{output=$Output; status=$op13Job.status; accelerator=$op13Job.accelerator; runtime_build_id=$op13Job.runtime_build_id; imported_bytes=$op13Job.imported_bytes; peak_host_allocated_bytes=$op13Job.peak_host_allocated_bytes; peak_guest_work_bytes=$op13Job.peak_guest_work_bytes; cleanup=$op13Job.cleanup}
}
$op13Result = $null
try {
    Invoke-Op13Portable 'inventory' @('inventory')
    $op13Inventory = Get-Content -LiteralPath (Join-Path $op13Run 'inventory-stdout.log') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($op13Inventory.build_id -ne $ExpectedRuntime -or $op13Inventory.patch_versions.privacy_security -notmatch 'recipe 11') { throw 'Portable package has incorrect runtime/recipe.' }
    Invoke-Op13Portable 'extract-first' @('extract','--cache',$op13Cache)
    $op13Runtime = Join-Path $op13Cache $op13Inventory.build_id
    $op13ResourcesBefore = @(Get-ChildItem -LiteralPath $op13Runtime -Recurse -File | ForEach-Object { [pscustomobject]@{path=$_.FullName; bytes=$_.Length; last_write_ticks=$_.LastWriteTimeUtc.Ticks} })
    Invoke-Op13Portable 'extract-reuse' @('extract','--cache',$op13Cache)
    $op13ResourcesAfter = @(Get-ChildItem -LiteralPath $op13Runtime -Recurse -File | ForEach-Object { [pscustomobject]@{path=$_.FullName; bytes=$_.Length; last_write_ticks=$_.LastWriteTimeUtc.Ticks} })
    if (($op13ResourcesBefore | ConvertTo-Json -Compress) -ne ($op13ResourcesAfter | ConvertTo-Json -Compress)) { throw 'Cache reuse unexpectedly rewrote extracted resources.' }
    [IO.File]::WriteAllText((Join-Path $op13Run 'cache-metadata.json'),($op13ResourcesAfter | ConvertTo-Json -Depth 5),[Text.UTF8Encoding]::new($false))
    $op13OutputWhpx = Join-Path $op13Run '任务 输出 WHPX 中文 🫧'
    Invoke-Op13Portable 'diagnose-whpx' @('diagnose','--cache',$op13Cache,'--out',$op13OutputWhpx,'--accelerator','whpx','--memory-mb','2048','--cpus','2')
    $op13Whpx = Read-Op13PortableJob $op13OutputWhpx
    $op13OutputTcg = Join-Path $op13Run '任务 输出 TCG 中文 🫧'
    Invoke-Op13Portable 'diagnose-tcg' @('diagnose','--cache',$op13Cache,'--out',$op13OutputTcg,'--accelerator','tcg','--memory-mb','2048','--cpus','2')
    $op13Tcg = Read-Op13PortableJob $op13OutputTcg
    $op13Denied = Join-Path $op13Run 'unowned-output'
    New-Item -ItemType Directory -Path $op13Denied | Out-Null
    [IO.File]::WriteAllText((Join-Path $op13Denied 'user-note.txt'),'retain',[Text.UTF8Encoding]::new($false))
    Invoke-Op13Portable 'cleanup-unowned-refused' @('cleanup','--out',$op13Denied) 1
    if ([IO.File]::ReadAllText((Join-Path $op13Denied 'user-note.txt')) -ne 'retain') { throw 'Unowned cleanup altered a user file.' }
    $op13Result = [ordered]@{success=$true; portable_executable=$op13Portable; package_bytes=(Get-Item -LiteralPath $op13Portable).Length; runtime_build_id=$op13Inventory.build_id; cache=$op13Cache; resource_count=$op13ResourcesAfter.Count; cache_reused_without_resource_rewrites=$true; whpx=$op13Whpx; tcg=$op13Tcg; commands=$op13Rows; empty_path=$true; external_runtime_env=$false; system_codecs_for_optional_video=$true; scope='Actual packed EXE execution in Chinese/spaces/emoji directory with empty PATH and no developer/runtime environment; first extraction, metadata-preserving cache reuse, real guest WHPX/TCG, success cleanup and unowned cleanup rejection. No ROM/device/image readback.'}
} catch {
    $op13Result = [ordered]@{success=$false; failure=$_.Exception.Message; portable_executable=$op13Portable; commands=$op13Rows}
    throw
} finally {
    if ($op13Result) { [IO.File]::WriteAllText((Join-Path $op13Run 'result.json'),($op13Result | ConvertTo-Json -Depth 12),[Text.UTF8Encoding]::new($false)) }
    foreach ($op13Var in $op13Previous.Keys) { [Environment]::SetEnvironmentVariable($op13Var,$op13Previous[$op13Var],'Process') }
}
Write-Output ('Portable validation passed: ' + $op13Run)
