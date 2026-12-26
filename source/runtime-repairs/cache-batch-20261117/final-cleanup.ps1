$ErrorActionPreference='Stop'
$taskRoot='E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui'
$taskReports=Join-Path $taskRoot 'reports\windows-cache-optimization-20261117'
$taskFinal=Get-Content -LiteralPath (Join-Path $taskReports 'windows-package-validation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$taskOld=Get-Content -LiteralPath (Join-Path $taskReports 'guest09-benchmark\windows-package-validation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if(-not $taskFinal.success -or $taskFinal.runtime_build_id -ne 'op13-rust-runtime-20261117-zstd-guest-10' -or $taskFinal.cleanup.status -ne 'removed'){throw 'Final packed executable acceptance required'}
$taskApp='E:\HyperOS Studio Windows optimized 20261117.exe'
if($taskFinal.executable -ne $taskApp -or (Get-Item -LiteralPath $taskApp).Length -ne $taskFinal.executable_bytes){throw 'Final executable does not match acceptance'}
function Assert-FinalPath([string]$Path,[string]$Root){
    $taskActual=(Resolve-Path -LiteralPath $Path).ProviderPath
    if(-not $taskActual.Equals([IO.Path]::GetFullPath($Path),[StringComparison]::OrdinalIgnoreCase) -or -not $taskActual.StartsWith($Root+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Cleanup path differs from explicit workspace target'}
    $taskCurrent=$taskActual
    while($taskCurrent){
        $taskEntry=Get-Item -LiteralPath $taskCurrent -Force
        if($taskEntry.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Cleanup path contains a link'}
        if($taskCurrent.Equals($Root,[StringComparison]::OrdinalIgnoreCase)){break}
        $taskCurrent=[IO.Path]::GetDirectoryName($taskCurrent)
    }
    return $taskActual
}
$taskOldExe='E:\HyperOS Studio Windows cache optimized 20261117.exe'
if(-not $taskOld.success -or $taskOld.executable -ne $taskOldExe -or (Get-Item -LiteralPath $taskOldExe).Length -ne $taskOld.executable_bytes){throw 'Intermediate executable identity differs'}
$taskOldExe=Assert-FinalPath $taskOldExe 'E:'
$taskCandidate=Assert-FinalPath (Join-Path $taskRoot 'runtime-candidate-cache-batch') $taskRoot
$taskMarker=Get-Content -LiteralPath (Join-Path $taskCandidate 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if($taskMarker.build_id -ne $taskOld.runtime_build_id){throw 'Intermediate runtime identity differs'}
$taskCache=Assert-FinalPath (Join-Path $taskRoot 'validation\windows-cache-final-20261117\cache') $taskRoot
if($taskCache -ne $taskFinal.cache){throw 'Final diagnostic cache differs'}
$taskCacheManifest=Get-Content -LiteralPath (Join-Path $taskCache 'op13-rust-runtime-20261117-zstd-guest-10\manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if($taskCacheManifest.build_id -ne $taskFinal.runtime_build_id){throw 'Final diagnostic cache build differs'}
$taskDelete=@(@{path=$taskOldExe;recursive=$false})
foreach($taskEntry in Get-ChildItem -LiteralPath $taskCandidate -Force){
    if($taskEntry.Name -in @('manifest.json','licenses')){continue}
    if($taskEntry.Name -notin @('rootfs.squashfs','vmlinuz','initrd.img','initrd.gz','qemu')){throw 'Unexpected intermediate runtime resource'}
    $taskDelete+=@{path=(Assert-FinalPath $taskEntry.FullName $taskRoot);recursive=[bool]$taskEntry.PSIsContainer}
}
$taskDelete+=@{path=$taskCache;recursive=$true}
foreach($taskItem in $taskDelete){
    if($taskItem.recursive -and (Get-ChildItem -LiteralPath $taskItem.path -Recurse -Force | Where-Object{$_.Attributes -band [IO.FileAttributes]::ReparsePoint})){throw 'Cleanup subtree contains a link'}
}
$taskFreeBefore=(Get-Volume -DriveLetter E).SizeRemaining
$taskDelete | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $taskReports 'final-cleanup-plan.json') -Encoding UTF8
foreach($taskItem in $taskDelete){
    if($taskItem.recursive){Remove-Item -LiteralPath $taskItem.path -Recurse -Force}else{Remove-Item -LiteralPath $taskItem.path -Force}
}
$taskFreeAfter=(Get-Volume -DriveLetter E).SizeRemaining
$taskResult=[ordered]@{success=$true;final_executable=$taskApp;final_candidate_retained=(Join-Path $taskRoot 'runtime-candidate-cache-final');intermediate_guest09_executable_and_resources_removed=$true;intermediate_manifest_licenses_sources_and_benchmark_evidence_retained=$true;final_diagnostic_extracted_cache_removed=$true;E_free_before=$taskFreeBefore;E_free_after=$taskFreeAfter;observed_E_free_increase=$taskFreeAfter-$taskFreeBefore;source_tools_ROM_user_backups_retained=$true;external_G_accessed=$false}
$taskResult | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $taskReports 'final-cleanup-result.json') -Encoding UTF8
$taskResult | ConvertTo-Json -Depth 4
