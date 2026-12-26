$ErrorActionPreference = 'Stop'
$op13Task=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$op13Exe=Join-Path $op13Task 'validation/host-release-final-03/op13-desktop.exe'
$op13Run=Join-Path $op13Task ('validation/cli-stdio-final03-verified-'+(Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $op13Run | Out-Null
$op13PreviousRuntime=$env:OP13_RUNTIME
try {
    $env:OP13_RUNTIME=Join-Path $op13Task 'runtime-candidate-verifier'
    $op13Args=@('diagnose','--out',(Join-Path $op13Run 'output'),'--accelerator','whpx','--memory-mb','2048','--cpus','2') | ForEach-Object { '"'+$_.Replace('"','\"')+'"' }
    $op13Watch=[Diagnostics.Stopwatch]::StartNew()
    $op13Process=Start-Process -FilePath $op13Exe -ArgumentList $op13Args -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $op13Run 'stdout.log') -RedirectStandardError (Join-Path $op13Run 'stderr.log')
    $op13Handle=$op13Process.Handle
    while(-not $op13Process.WaitForExit(1000)){if($op13Watch.Elapsed.TotalSeconds -gt 180){throw 'Bounded actual environment diagnostic timed out.'}}
    $op13Watch.Stop()
    $op13Job=Get-Content -LiteralPath (Join-Path $op13Run 'output/job.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $op13Success=$op13Process.ExitCode -eq 0 -and $op13Job.status -eq 'completed' -and $op13Job.cleanup.status -eq 'removed'
    $op13Result=[ordered]@{success=$op13Success;exe=$op13Exe;run=$op13Run;exit_code=$op13Process.ExitCode;seconds=$op13Watch.Elapsed.TotalSeconds;runtime=$op13Job.runtime_build_id;status=$op13Job.status;cleanup=$op13Job.cleanup;purpose='Actual child stdio pipe diagnostic after the observed NUL EOF spin fix.'}
    [IO.File]::WriteAllText((Join-Path $op13Run 'result.json'),($op13Result|ConvertTo-Json -Depth 6),[Text.UTF8Encoding]::new($false))
    $op13Result|ConvertTo-Json -Depth 6
    if(-not $op13Success){throw 'Real final03 environment diagnostic failed.'}
} finally { $env:OP13_RUNTIME=$op13PreviousRuntime }
