param([string]$TaskRoot = (Join-Path $PSScriptRoot '..'))
$ErrorActionPreference = 'Stop'
$op13Root = [IO.Path]::GetFullPath($TaskRoot)
$op13Previous = Join-Path $op13Root 'runtime-candidate-rg'
$op13Candidate = Join-Path $op13Root 'runtime-candidate-tools'
$op13ManifestPath = Join-Path $op13Candidate 'manifest.json'
if (Test-Path -LiteralPath $op13ManifestPath) { throw 'Candidate manifest already integrated; do not replace it.' }
$op13Manifest = Get-Content -LiteralPath (Join-Path $op13Previous 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$op13Repair = Get-Content -LiteralPath (Join-Path $op13Root 'validation/runtime-tools-repair-20261116/result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($op13Repair.exit_code -ne 0 -or -not $op13Repair.complete_current_lhdc_gate_passed -or $op13Repair.existing_staging_changed.Count -ne 0) {
    throw 'Tool-only runtime closure did not pass its preservation boundary.'
}
if ((Get-Item -LiteralPath (Join-Path $op13Candidate 'rootfs.squashfs')).Length -ne $op13Repair.image_bytes) { throw 'Root image length disagrees with build result.' }
foreach ($op13Name in @('vmlinuz','initrd.gz','qemu')) {
    $op13Source = Join-Path $op13Previous $op13Name
    $op13Target = Join-Path $op13Candidate $op13Name
    if (Test-Path -LiteralPath $op13Target) {
        if ($op13Name -eq 'vmlinuz' -and (Get-Item -LiteralPath $op13Target).Length -eq (Get-Item -LiteralPath $op13Source).Length) { continue }
        throw ('Unexpected preexisting candidate resource: ' + $op13Name)
    }
    Copy-Item -LiteralPath $op13Source -Destination $op13Target -Recurse
}
$op13Manifest.build_id = 'op13-rust-runtime-20261116-zstd-guest-03'
$op13Manifest.built_at = (Get-Date).ToString('o')
$op13Manifest.squashfs_bytes = $op13Repair.image_bytes
$op13Manifest.build_seconds = $op13Repair.build_seconds
$op13Manifest.includes += 'e2fsck and resize2fs 1.47.2: required current LHDC lifecycle gate; actual existing ELF closure'
$op13Manifest.validation.full_selected_rom_pipeline = 'Preserved first input import; guest02 completed runtime and tango, native stopped at missing e2fsck. This tool-only guest03 adds e2fsck and resize2fs; full resume completion is pending actual host validation.'
$op13Manifest.validation.reports += 'reports/runtime-tools-repair-RESULTS.md'
$op13Manifest.resume_compatible_builds = @('op13-rust-runtime-20261115-zstd-guest-02','op13-rust-runtime-20261115-zstd-guest-01')
$op13Manifest.resume_compatibility_basis = 'Only rg, e2fsck and resize2fs added across guest01->guest03; QEMU retains guest02 process-local UTF-8 resources. Every previously staged file and symlink remains unchanged; 308 selected port sources, all three guest entry/protocol/pipeline files, current LHDC gate, input layout and job schema are unchanged. Compatibility is limited to these explicitly named builds.'
$op13Manifest.runtime_repair = $op13Repair
$op13Manifest.root_measurement.files += 2
$op13Manifest.root_measurement.logical_bytes += 449560
$op13Resources = @(Get-ChildItem -LiteralPath $op13Candidate -Recurse -File)
$op13Manifest.distribution_measurement.files_without_manifest = $op13Resources.Count
$op13Manifest.distribution_measurement.logical_bytes_without_manifest = ($op13Resources | Measure-Object -Property Length -Sum).Sum
[IO.File]::WriteAllText($op13ManifestPath, ($op13Manifest | ConvertTo-Json -Depth 32), [Text.UTF8Encoding]::new($false))
[ordered]@{build_id=$op13Manifest.build_id; root_bytes=$op13Manifest.squashfs_bytes; compatible=$op13Manifest.resume_compatible_builds; resources_bytes=$op13Manifest.distribution_measurement.logical_bytes_without_manifest} | ConvertTo-Json
