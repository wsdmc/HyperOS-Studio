param([string]$TaskRoot = (Join-Path $PSScriptRoot '..'))
$ErrorActionPreference = 'Stop'
$op13Root = [IO.Path]::GetFullPath($TaskRoot)
$op13Previous = Join-Path $op13Root 'runtime-candidate-openssl'
$op13Candidate = Join-Path $op13Root 'runtime-candidate-recipe11'
$op13ManifestPath = Join-Path $op13Candidate 'manifest.json'
if (Test-Path -LiteralPath $op13ManifestPath) { throw 'Recipe11 manifest already integrated; do not replace it.' }
$op13Manifest = Get-Content -LiteralPath (Join-Path $op13Previous 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$op13Repair = Get-Content -LiteralPath (Join-Path $op13Root 'validation/runtime-privacy-recipe11-20261116/result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($op13Repair.exit_code -ne 0 -or $op13Repair.recipe -ne 11 -or -not $op13Repair.other_existing_stage_files_unchanged -or -not $op13Repair.guest_three_files_unchanged -or -not $op13Repair.selected_sources_equal -or $op13Repair.recipe_fixture_exit_code -ne 0) { throw 'Recipe11 exact source delta did not pass its preservation boundary.' }
if ((Get-Item -LiteralPath (Join-Path $op13Candidate 'rootfs.squashfs')).Length -ne $op13Repair.image_bytes) { throw 'Recipe11 root length disagrees with build result.' }
foreach ($op13Name in @('vmlinuz','initrd.gz','qemu')) {
    $op13Target = Join-Path $op13Candidate $op13Name
    if (Test-Path -LiteralPath $op13Target) { throw ('Unexpected preexisting recipe11 resource: ' + $op13Name) }
    Copy-Item -LiteralPath (Join-Path $op13Previous $op13Name) -Destination $op13Target -Recurse
}
$op13Manifest.build_id = 'op13-rust-runtime-20261116-zstd-guest-05'
$op13Manifest.built_at = (Get-Date).ToString('o')
$op13Manifest.squashfs_bytes = $op13Repair.image_bytes
$op13Manifest.build_seconds = $op13Repair.build_seconds
$op13Manifest.root_measurement = $op13Repair.root_measurement
$op13Manifest | Add-Member -NotePropertyName root_measurement_basis -NotePropertyValue 'Fresh private-staging measurement after exact recipe11 delta: deduplicated inode logical length and st_blocks allocation. This is build staging, not Windows runtime cache allocation.' -Force
$op13Manifest.patch_versions.privacy_security = '0.5.1 recipe 11; Analytics, MiTrust and phone manager retained; only explicitly withdrawn profiles/methods reverted'
$op13Manifest.source_sync.checked_files = $op13Repair.selected_source_files
$op13Manifest.source_sync.report = 'validation/runtime-privacy-recipe11-20261116/staging-delta.json'
$op13Manifest.validation.full_selected_rom_pipeline = 'Preserved job cancelled before privacy began; exact recipe11 source delta verified, all 23 migration checks pass with bundled Python. Complete 20-stage build/5IMG/ACK/cleanup resumes under stage-gated guest05 compatibility; final result pending.'
$op13Manifest.validation.reports += 'reports/runtime-recipe11-RESULTS.md'
$op13Manifest.resume_compatible_builds = @('op13-rust-runtime-20261116-zstd-guest-04','op13-rust-runtime-20261116-zstd-guest-03','op13-rust-runtime-20261115-zstd-guest-02','op13-rust-runtime-20261115-zstd-guest-01')
$op13Manifest | Add-Member -NotePropertyName resume_requires_unstarted_stages -NotePropertyValue @('patch:privacy') -Force
$op13Manifest.resume_compatibility_basis = 'Prior guest01->guest04 tool additions retained. Guest05 only refreshes the explicitly authorized privacy 0.5.1 recipe11 nine changed/three added sources; all other staged files, guest protocol/schema, fixed payloads, signing materials and phase order are unchanged. Build upgrades require a complete acknowledged guest-state record proving patch:privacy has never started; started/completed privacy jobs require a fresh build. Diagnostic jobs may resume. Limited to the named predecessor builds.'
$op13Manifest | Add-Member -NotePropertyName privacy_recipe11_refresh -NotePropertyValue $op13Repair -Force
$op13Resources = @(Get-ChildItem -LiteralPath $op13Candidate -Recurse -File)
$op13Manifest.distribution_measurement.files_without_manifest = $op13Resources.Count
$op13Manifest.distribution_measurement.logical_bytes_without_manifest = ($op13Resources | Measure-Object -Property Length -Sum).Sum
$op13Manifest.distribution_measurement.allocation_measurement_method = 'Fresh Windows FILE_STANDARD_INFO allocation is measured during final host package/cache validation; source logical lengths are measured here.'
[IO.File]::WriteAllText($op13ManifestPath, ($op13Manifest | ConvertTo-Json -Depth 32), [Text.UTF8Encoding]::new($false))
[ordered]@{build_id=$op13Manifest.build_id; root_bytes=$op13Manifest.squashfs_bytes; compatible=$op13Manifest.resume_compatible_builds; unstarted=$op13Manifest.resume_requires_unstarted_stages; resources_bytes=$op13Manifest.distribution_measurement.logical_bytes_without_manifest} | ConvertTo-Json
