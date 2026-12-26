param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$op13Task = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$op13Python = 'C:/Users/a1510/AppData/Local/Programs/Python/Python312/python.exe'
$op13Arguments = @(
    '-B', (Join-Path $op13Task 'reports/finalize-delivery.py'),
    '--run', (Join-Path $op13Task 'validation/rom-full-20261115-230656'),
    '--package-report', (Join-Path $op13Task 'reports/package-guest08-final05-result.json'),
    '--portable-result', (Join-Path $op13Task 'validation/portable-guest08-final05-中文 空格 🫧-20261116/result.json'),
    '--packed-gui-result', (Join-Path $op13Task 'validation/packed-gui-final-20261116-151019/result.json'),
    '--allocation-report', (Join-Path $op13Task 'reports/guest08-final05-package-cache-allocation.json'),
    '--host-test-log', (Join-Path $op13Task 'reports/cargo-tests-final05.log'),
    '--host-test-exit', (Join-Path $op13Task 'reports/cargo-tests-final05-exit.txt'),
    '--host-build-log', (Join-Path $op13Task 'reports/cargo-build-final05.log'),
    '--host-build-exit', (Join-Path $op13Task 'reports/cargo-build-final05-exit.txt'),
    '--rom-requirements', (Join-Path $op13Task 'reports/final-rom-requirements.json'),
    '--runtime-build-id', 'op13-rust-runtime-20261116-zstd-guest-08'
)
if ($CheckOnly) { $op13Arguments += '--check-only' }
& $op13Python @op13Arguments
exit $LASTEXITCODE
