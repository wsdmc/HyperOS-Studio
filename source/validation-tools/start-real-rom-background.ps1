param(
    [string]$Exe,
    [string]$Runtime,
    [string]$RunDirectory,
    [switch]$Resume,
    [int]$MemoryMb = 3072,
    [int]$Cpus = 4,
    [ValidateSet('whpx','tcg','auto')][string]$Accelerator = 'whpx'
)

$ErrorActionPreference = 'Stop'
$op13Task = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$op13Run = [IO.Path]::GetFullPath($RunDirectory)
if (-not $op13Run.StartsWith($op13Task + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Background build must use the isolated task validation directory.'
}
$op13Active = @(Get-CimInstance Win32_Process -Filter "Name = 'qemu-system-x86_64.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains((Join-Path $op13Run 'output/runtime/work.qcow2').Replace('/', '\'))
})
if ($op13Active.Count -gt 0) { throw 'The selected work disk is still in use by QEMU.' }
New-Item -ItemType Directory -Path $op13Run -Force | Out-Null
$op13Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$op13Args = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'run-real-rom.ps1'),
    '-Exe', [IO.Path]::GetFullPath($Exe), '-Runtime', [IO.Path]::GetFullPath($Runtime), '-RunDirectory', $op13Run,
    '-MemoryMb', [string]$MemoryMb, '-Cpus', [string]$Cpus, '-Accelerator', $Accelerator)
if ($Resume) { $op13Args += '-Resume' }
$op13Quoted = $op13Args | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }
$op13Shell = Join-Path $PSHOME 'powershell.exe'
$op13Process = Start-Process -FilePath $op13Shell -ArgumentList $op13Quoted -WorkingDirectory $op13Task -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $op13Run ("background-$op13Stamp-stdout.log")) `
    -RedirectStandardError (Join-Path $op13Run ("background-$op13Stamp-stderr.log"))
$op13Result = [ordered]@{
    supervisor_pid = $op13Process.Id
    started_at = (Get-Date).ToString('o')
    exe = [IO.Path]::GetFullPath($Exe)
    runtime = [IO.Path]::GetFullPath($Runtime)
    run = $op13Run
    resume = [bool]$Resume
    result_pattern = 'resume-*-result.json'
    note = 'Independent hidden supervisor; the terminal tool does not wait for this sustained build.'
}
$op13Result | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $op13Run ("background-$op13Stamp-process.json")) -Encoding UTF8
$op13Result | ConvertTo-Json
