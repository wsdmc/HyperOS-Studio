param([string]$TaskRoot = (Join-Path $PSScriptRoot '..'))
$ErrorActionPreference = 'Stop'
$op13Root = [IO.Path]::GetFullPath($TaskRoot)
$op13Previous = Join-Path $op13Root 'runtime-candidate-recipe11'
$op13Candidate = Join-Path $op13Root 'runtime-candidate-verifier'
$op13ManifestPath = Join-Path $op13Candidate 'manifest.json'
if (Test-Path -LiteralPath $op13ManifestPath) { throw 'Verifier runtime already integrated; do not replace it.' }
$op13Manifest = Get-Content -LiteralPath (Join-Path $op13Previous 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($op13Manifest.build_id -ne 'op13-rust-runtime-20261116-zstd-guest-05') { throw 'Unexpected predecessor runtime.' }
$op13Repair = Get-Content -LiteralPath (Join-Path $op13Root 'validation/runtime-verifier-repair-20261116/result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$op13Fixture = Get-Content -LiteralPath (Join-Path $op13Root 'validation/runtime-verifier-repair-20261116/float-default-fixture-result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($op13Repair.exit_code -ne 0 -or $op13Repair.patch_recipe_unchanged -ne 11 -or -not $op13Repair.guest_protocol_unchanged -or -not $op13Repair.signing_and_fixed_payloads_unchanged -or $op13Repair.fixture_exit_code -ne 0 -or -not $op13Fixture.ok -or $op13Fixture.total -ne 53 -or $op13Fixture.passed -ne 53) { throw 'Exact verifier repair did not pass its preservation boundary.' }
if ($op13Repair.selected_source_files -ne 311 -or @($op13Repair.staged_delta).Count -ne 1 -or @($op13Repair.authorized_source_difference).Count -ne 1 -or $op13Repair.authorized_source_difference[0] -ne 'common/privacy_cloud_patch/verify_classes.py' -or $op13Repair.shared_sources_written -or $op13Repair.source_rom_or_work_disk_written) { throw 'Unexpected verifier source delta.' }
if ((Get-Item -LiteralPath (Join-Path $op13Candidate 'rootfs.squashfs')).Length -ne $op13Repair.root_bytes) { throw 'Verifier root length disagrees with build result.' }
foreach ($op13Name in @('vmlinuz','initrd.gz','qemu','licenses')) {
    $op13Target = Join-Path $op13Candidate $op13Name
    if (Test-Path -LiteralPath $op13Target) { throw ('Unexpected preexisting verifier resource: ' + $op13Name) }
    Copy-Item -LiteralPath (Join-Path $op13Previous $op13Name) -Destination $op13Target -Recurse
}
$op13Manifest.build_id = 'op13-rust-runtime-20261116-zstd-guest-06'
$op13Manifest.built_at = (Get-Date).ToString('o')
$op13Manifest.squashfs_bytes = $op13Repair.root_bytes
$op13Manifest.build_seconds = $op13Repair.build_seconds
$op13Manifest.root_measurement = $op13Repair.root_measurement
$op13Manifest.root_measurement_basis = 'Fresh private staging; deduplicated inode logical length and st_blocks allocation after the single verifier repair. Not Windows runtime cache allocation.'
$op13Manifest.source_sync.checked_files = 311
$op13Manifest.source_sync.all_equal = $false
$op13Manifest.source_sync.comparison = 'Direct source bytes with CRLF normalized; 310 selected sources match shared Windows/Ubuntu sources; one exact authorized private verifier difference. No digests; shared sources unchanged.'
$op13Manifest.source_sync.report = 'validation/runtime-verifier-repair-20261116/result.json'
$op13Manifest.source_sync | Add-Member -NotePropertyName unchanged_shared_source_files -NotePropertyValue 310 -Force
$op13Manifest.source_sync | Add-Member -NotePropertyName authorized_private_differences -NotePropertyValue @('common/privacy_cloud_patch/verify_classes.py: normalize only static positive F 0.0f default') -Force
$op13Manifest.validation.full_selected_rom_pipeline = 'Original failed Guard candidate full-class verification passed after exact positive float default normalization; bundled Python boundary fixture 53/53. Full twenty-stage resumed ROM build, five IMG ACKs and cleanup pending.'
$op13Manifest.validation.reports += @('reports/runtime-privacy-failure-RESULTS.md','validation/runtime-verifier-repair-20261116/result.json','validation/runtime-verifier-repair-20261116/float-default-fixture-result.json')
$op13Manifest.resume_compatible_builds = @('op13-rust-runtime-20261116-zstd-guest-05')
$op13Manifest.PSObject.Properties.Remove('resume_requires_unstarted_stages')
$op13Manifest.resume_compatibility_basis = 'Only guest05 is compatible. Guest06 changes one verifier normalization for an omitted static positive float zero default; recipe11, phase order, guest protocol/schema, selected patch methods, signing materials and fixed payloads are unchanged. A failed/running privacy attempt under guest05 may retry normally. No compatibility with guest01 through guest04: the earlier recipe11 migration still requires its original unstarted-privacy gate.'
$op13Manifest | Add-Member -NotePropertyName static_float_verifier_repair -NotePropertyValue $op13Repair -Force
$op13Resources = @(Get-ChildItem -LiteralPath $op13Candidate -Recurse -File)
$op13Manifest.distribution_measurement.files_without_manifest = $op13Resources.Count
$op13Manifest.distribution_measurement.logical_bytes_without_manifest = ($op13Resources | Measure-Object -Property Length -Sum).Sum
[IO.File]::WriteAllText($op13ManifestPath, ($op13Manifest | ConvertTo-Json -Depth 32), [Text.UTF8Encoding]::new($false))
$op13Integration = [ordered]@{build_id=$op13Manifest.build_id; root_bytes=$op13Manifest.squashfs_bytes; compatible=$op13Manifest.resume_compatible_builds; unstarted_stage_gate_removed=$true; resources=$op13Resources.Count; resources_bytes=$op13Manifest.distribution_measurement.logical_bytes_without_manifest; fixture_passed=$op13Fixture.passed; shared_selected_sources_equal=310; authorized_private_source_differences=1}
[IO.File]::WriteAllText((Join-Path $op13Root 'reports/runtime-verifier-integration.json'), ($op13Integration | ConvertTo-Json -Depth 6), [Text.UTF8Encoding]::new($false))
$op13Integration | ConvertTo-Json -Depth 6
