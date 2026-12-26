$ErrorActionPreference='Stop'
$taskRoot='E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui'
$taskReports=Join-Path $taskRoot 'reports\windows-cache-optimization-20261117'
$taskValidation=Get-Content -LiteralPath (Join-Path $taskReports 'windows-package-validation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if(-not $taskValidation.success -or $taskValidation.runtime_build_id -ne 'op13-rust-runtime-20261117-zstd-guest-09' -or $taskValidation.cleanup.status -ne 'removed'){throw 'Actual new package success and owned work disk cleanup required'}
$taskAudit=Get-Content -LiteralPath (Join-Path $taskReports 'cleanup-audit.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$taskAuditFiles=@{}
foreach($taskRow in $taskAudit.files){if($taskAuditFiles.ContainsKey($taskRow.path)){throw 'Duplicate cleanup audit path'}; $taskAuditFiles[$taskRow.path]=$taskRow}
$taskCandidates=@('runtime-candidate-dolby107','runtime-candidate-openssl','runtime-candidate-recipe11','runtime-candidate-rg','runtime-candidate-tools','runtime-candidate-verifier')
function Assert-TaskPath([string]$Path,[string]$ExpectedRoot){
    $taskResolved=(Resolve-Path -LiteralPath $Path).ProviderPath
    $taskExpected=[IO.Path]::GetFullPath($Path)
    if(-not $taskResolved.Equals($taskExpected,[StringComparison]::OrdinalIgnoreCase) -or -not $taskResolved.StartsWith($ExpectedRoot+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Cleanup path is outside explicit isolated root'}
    $taskCurrent=Get-Item -LiteralPath $taskResolved -Force
    while($null -ne $taskCurrent){
        if($taskCurrent.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Cleanup path contains a link'}
        if($taskCurrent.FullName.Equals($ExpectedRoot,[StringComparison]::OrdinalIgnoreCase)){break}
        $taskCurrent=$taskCurrent.Parent
        if(-not $taskCurrent){$taskCurrent=Get-Item -LiteralPath ([IO.Path]::GetDirectoryName($taskResolved)) -Force; $taskResolved=$taskCurrent.FullName}
    }
    return $taskExpected
}
$taskPlan=@()
$taskKeep=@()
foreach($taskName in $taskCandidates){
    $taskDir=Assert-TaskPath (Join-Path $taskRoot $taskName) $taskRoot
    $taskManifest=Get-Content -LiteralPath (Join-Path $taskDir 'manifest.json') -Raw -Encoding UTF8
    $taskKeep+=@{path=(Join-Path $taskDir 'manifest.json');text=$taskManifest}
    foreach($taskEntry in (Get-ChildItem -LiteralPath $taskDir -Force)){
        if($taskEntry.Name -in @('manifest.json','licenses')){continue}
        if($taskEntry.Name -notin @('rootfs.squashfs','vmlinuz','initrd.img','initrd.gz','qemu')){throw 'Unexpected old candidate entry; refuse cleanup'}
        $taskPath=Assert-TaskPath $taskEntry.FullName $taskRoot
        if($taskEntry.PSIsContainer -and (Get-ChildItem -LiteralPath $taskPath -Recurse -Force | Where-Object{$_.Attributes -band [IO.FileAttributes]::ReparsePoint})){throw 'Old candidate subtree contains a link'}
        $taskFiles=if($taskEntry.PSIsContainer){@(Get-ChildItem -LiteralPath $taskPath -Recurse -File -Force)}else{@($taskEntry)}
        foreach($taskFile in $taskFiles){
            $taskObserved=$taskAuditFiles[$taskFile.FullName]
            if(-not $taskObserved -or $taskObserved.logical_bytes -ne $taskFile.Length){throw 'Candidate differs from the explicit cleanup audit'}
        }
        $taskPlan+=@{path=$taskPath;recursive=[bool]$taskEntry.PSIsContainer;files=$taskFiles.Count}
    }
}
$taskCache=Join-Path $taskRoot 'validation\windows-cache-optimized-20261117\cache'
if(-not $taskCache.Equals($taskValidation.cache,[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected diagnostic cache'}
$taskCache=Assert-TaskPath $taskCache (Join-Path $taskRoot 'validation\windows-cache-optimized-20261117')
$taskCacheManifest=Get-Content -LiteralPath (Join-Path $taskCache 'op13-rust-runtime-20261117-zstd-guest-09\manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if($taskCacheManifest.build_id -ne $taskValidation.runtime_build_id){throw 'Diagnostic cache identity differs'}
$taskCacheEntries=@(Get-ChildItem -LiteralPath $taskCache -Recurse -Force)
if($taskCacheEntries | Where-Object{$_.Attributes -band [IO.FileAttributes]::ReparsePoint}){throw 'Diagnostic cache contains a link'}
$taskCacheBytes=($taskCacheEntries | Where-Object{-not $_.PSIsContainer} | Measure-Object -Property Length -Sum).Sum
$taskFreeBefore=(Get-Volume -DriveLetter E).SizeRemaining
$taskPlan | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $taskReports 'cleanup-command-plan.json') -Encoding UTF8
foreach($taskItem in $taskPlan){
    if($taskItem.recursive){Remove-Item -LiteralPath $taskItem.path -Recurse -Force}else{Remove-Item -LiteralPath $taskItem.path -Force}
}
Remove-Item -LiteralPath $taskCache -Recurse -Force
foreach($taskItem in $taskKeep){if((Get-Content -LiteralPath $taskItem.path -Raw -Encoding UTF8) -ne $taskItem.text){throw 'Old manifest evidence changed'}}
$taskFreeAfter=(Get-Volume -DriveLetter E).SizeRemaining
$taskResult=[ordered]@{success=$true;old_candidates=$taskCandidates;old_runtime_data_allocated_bytes_released=$taskAudit.scenarios.keep_manifest_and_licenses.allocated_bytes_reclaimable;diagnostic_extracted_cache_logical_bytes_removed=$taskCacheBytes;E_free_before=$taskFreeBefore;E_free_after=$taskFreeAfter;observed_E_free_increase=$taskFreeAfter-$taskFreeBefore;old_manifests_and_licenses_preserved=$true;source_tools_ROM_and_user_backups_preserved=$true;new_candidate_and_final_executable_preserved=$true;external_G_accessed=$false}
$taskResult | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $taskReports 'cleanup-result.json') -Encoding UTF8
$taskResult | ConvertTo-Json -Depth 5
