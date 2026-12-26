param([ValidateSet('package','test')][string]$Action)
$ErrorActionPreference='Stop'
$taskRoot='E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui'
$taskReports=Join-Path $taskRoot 'reports\windows-cache-optimization-20261117'
$taskRuntime=Join-Path $taskRoot 'runtime-candidate-cache-final'
$taskHost=Join-Path $taskRoot 'validation\complete-offline-rebuild-20261117\HyperOS Studio rebuilt.exe'
$taskExe='E:\HyperOS Studio Windows optimized 20261117.exe'
$taskRun=Join-Path $taskRoot 'validation\windows-cache-final-20261117'
$taskBuild='op13-rust-runtime-20261117-zstd-guest-10'
$taskManifest=Get-Content -LiteralPath (Join-Path $taskRuntime 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if($taskManifest.build_id -ne $taskBuild -or -not $taskManifest.cache_batch_integration.staged_tests_passed){throw 'Cache candidate source integration not validated'}
function Invoke-TaskProcess([string]$Executable,[string]$Name,[string[]]$Arguments,[string]$WorkingDirectory){
    $taskQuoted=$Arguments | ForEach-Object {'"'+$_.Replace('"','\"')+'"'}
    $taskWatch=[Diagnostics.Stopwatch]::StartNew()
    $taskProc=Start-Process -FilePath $Executable -ArgumentList $taskQuoted -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $taskReports ($Name+'-stdout.log')) -RedirectStandardError (Join-Path $taskReports ($Name+'-stderr.log'))
    $taskHandle=$taskProc.Handle
    $taskPrinted=0
    while(-not $taskProc.WaitForExit(1000)){
        if($taskWatch.Elapsed.TotalSeconds -gt 600){$taskProc.Kill(); throw ('Current isolated command timed out: '+$Name)}
        if($taskWatch.Elapsed.TotalSeconds -gt $taskPrinted+25){Write-Output ($Name+' running '+[int]$taskWatch.Elapsed.TotalSeconds+'s'); $taskPrinted=[int]$taskWatch.Elapsed.TotalSeconds}
    }
    $taskWatch.Stop()
    $taskRow=[ordered]@{name=$Name;exit_code=$taskProc.ExitCode;seconds=$taskWatch.Elapsed.TotalSeconds;executable=$Executable}
    $taskRow | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $taskReports ($Name+'-result.json')) -Encoding UTF8
    if($taskProc.ExitCode -ne 0){throw ('Isolated command failed: '+$Name+' exit '+$taskProc.ExitCode)}
    Write-Output ($Name+' exit 0 · '+[math]::Round($taskWatch.Elapsed.TotalSeconds,2)+'s')
}
if($Action -eq 'package'){
    if(Test-Path -LiteralPath $taskExe){throw 'Optimized executable already exists; do not overwrite'}
    Invoke-TaskProcess $taskHost 'package' @('package','--source',$taskRuntime,'--output',$taskExe) $taskRoot
    $taskBytes=(Get-Item -LiteralPath $taskExe).Length
    if($taskBytes -ge 4294967296){throw 'Windows package exceeds loader boundary'}
    Write-Output ('Optimized Windows executable: '+$taskExe+' · '+$taskBytes+' bytes')
    exit 0
}
if(Test-Path -LiteralPath $taskRun){throw 'Diagnostic run directory exists; retain previous evidence'}
[void][IO.Directory]::CreateDirectory($taskRun)
$taskPrevious=@{}
foreach($taskName in @('OP13_RUNTIME','JAVA_HOME','ANDROID_NDK_HOME','PYTHONHOME','PYTHONPATH')){
    $taskPrevious[$taskName]=[Environment]::GetEnvironmentVariable($taskName,'Process')
    [Environment]::SetEnvironmentVariable($taskName,$null,'Process')
}
try{
    Invoke-TaskProcess $taskExe 'inventory' @('inventory') $taskRun
    $taskInventory=Get-Content -LiteralPath (Join-Path $taskReports 'inventory-stdout.log') -Raw -Encoding UTF8 | ConvertFrom-Json
    if($taskInventory.build_id -ne $taskBuild){throw 'Packed runtime identity differs'}
    $taskCache=Join-Path $taskRun 'cache'
    Invoke-TaskProcess $taskExe 'extract-first' @('extract','--cache',$taskCache) $taskRun
    $taskExtracted=Join-Path $taskCache $taskBuild
    $taskBefore=@(Get-ChildItem -LiteralPath $taskExtracted -Recurse -File | Sort-Object FullName | ForEach-Object{[pscustomobject]@{path=$_.FullName;bytes=$_.Length;ticks=$_.LastWriteTimeUtc.Ticks}})
    Invoke-TaskProcess $taskExe 'extract-reuse' @('extract','--cache',$taskCache) $taskRun
    $taskAfter=@(Get-ChildItem -LiteralPath $taskExtracted -Recurse -File | Sort-Object FullName | ForEach-Object{[pscustomobject]@{path=$_.FullName;bytes=$_.Length;ticks=$_.LastWriteTimeUtc.Ticks}})
    if(($taskBefore | ConvertTo-Json -Compress) -ne ($taskAfter | ConvertTo-Json -Compress)){throw 'Extracted cache reuse rewrote resources'}
    $taskOut=Join-Path $taskRun 'diagnose'
    Invoke-TaskProcess $taskExe 'diagnose-whpx' @('diagnose','--cache',$taskCache,'--out',$taskOut,'--accelerator','whpx','--memory-mb','2048','--cpus','2') $taskRun
    $taskJob=Get-Content -LiteralPath (Join-Path $taskOut 'job.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if($taskJob.status -ne 'completed' -or $taskJob.guest_finished -ne 'completed' -or $taskJob.cleanup.status -ne 'removed' -or $taskJob.runtime_build_id -ne $taskBuild){throw 'New packed guest did not complete diagnostic and cleanup'}
    if(Test-Path -LiteralPath (Join-Path $taskOut 'runtime')){throw 'Completed diagnostic retained owned work disk'}
    $taskLedger=@(Get-Content -LiteralPath (Join-Path $taskOut 'export-paths.jsonl') -Encoding UTF8 | ForEach-Object{$_ | ConvertFrom-Json})
    $taskRecord=@($taskLedger | Where-Object{$_.original_path -eq 'records/cache-batch-diagnostic.json' -and $_.status -eq 'completed'})[-1]
    if(-not $taskRecord -or $taskRecord.stored_path -notmatch '^records/files/[0-9]{8}-cache-batch-diagnostic\.json$'){throw 'Actual cache diagnostic export is missing'}
    $taskDiagnosticPath=Join-Path $taskOut $taskRecord.stored_path
    if((Get-Item -LiteralPath $taskDiagnosticPath).Length -ne $taskRecord.bytes -or $taskJob.transfers.($taskRecord.stored_path) -ne $taskRecord.bytes){throw 'Cache diagnostic export was not fully acknowledged'}
    $taskDiagnostic=Get-Content -LiteralPath $taskDiagnosticPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if($taskDiagnostic.status -ne 'passed' -or $taskDiagnostic.runtime_build_id -ne $taskBuild -or $taskDiagnostic.tests.check_groups -ne 15 -or $taskDiagnostic.smoke.checks.Count -ne 5 -or -not $taskDiagnostic.fixtures_cleaned -or $taskDiagnostic.benchmark_requested -ne $false -or $null -ne $taskDiagnostic.benchmark -or $null -ne $taskDiagnostic.executions.benchmark -or $taskDiagnostic.executions.tests.exit_code -ne 0 -or $taskDiagnostic.executions.smoke.exit_code -ne 0){throw 'Actual guest cache test result is incomplete'}
    Copy-Item -LiteralPath $taskDiagnosticPath -Destination (Join-Path $taskReports 'actual-windows-guest-cache-result.json')
    $taskResult=[ordered]@{success=$true;runtime_build_id=$taskBuild;executable=$taskExe;executable_bytes=(Get-Item -LiteralPath $taskExe).Length;output=$taskOut;cache=$taskCache;cache_reuse_preserved_metadata=$true;diagnostic_export=$taskRecord.stored_path;guest_status=$taskJob.guest_finished;host_status=$taskJob.status;cleanup=$taskJob.cleanup;cache_tests=$taskDiagnostic.tests.check_groups;cache_smoke=$taskDiagnostic.smoke.checks.Count;actual_windows_guest=$true;external_runtime_env=$false;full_ROM_rerun=$false;img_readback=$false;external_G_accessed=$false}
    $taskResult | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $taskReports 'windows-package-validation.json') -Encoding UTF8
    $taskResult | ConvertTo-Json -Depth 8
}finally{
    foreach($taskName in $taskPrevious.Keys){[Environment]::SetEnvironmentVariable($taskName,$taskPrevious[$taskName],'Process')}
}
