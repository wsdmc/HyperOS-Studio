$ErrorActionPreference = 'Stop'
$taskRoot = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui'
$qemuSource = 'E:\MIO\OnePlus13-HyperOS4-work\research\portable-windows-20261110\qemu'
$qemuTarget = Join-Path $taskRoot 'runtime\qemu'
New-Item -ItemType Directory -Force -Path $qemuTarget | Out-Null

function Read-PEImports([string] $path) {
    $bytes = [System.IO.File]::ReadAllBytes($path)
    $peOffset = [BitConverter]::ToInt32($bytes, 0x3c)
    if ([BitConverter]::ToUInt32($bytes, $peOffset) -ne 0x00004550) { throw "Invalid PE: $path" }
    $sectionCount = [BitConverter]::ToUInt16($bytes, $peOffset + 6)
    $optionalSize = [BitConverter]::ToUInt16($bytes, $peOffset + 20)
    $optional = $peOffset + 24
    $magic = [BitConverter]::ToUInt16($bytes, $optional)
    $dataDirectory = if ($magic -eq 0x20b) { $optional + 112 } elseif ($magic -eq 0x10b) { $optional + 96 } else { throw 'Unknown PE format' }
    $sections = @()
    for ($index = 0; $index -lt $sectionCount; $index++) {
        $row = $optional + $optionalSize + 40 * $index
        $sections += [pscustomobject]@{
            VA = [BitConverter]::ToUInt32($bytes, $row + 12)
            Size = [Math]::Max([BitConverter]::ToUInt32($bytes, $row + 8), [BitConverter]::ToUInt32($bytes, $row + 16))
            Raw = [BitConverter]::ToUInt32($bytes, $row + 20)
        }
    }
    function Convert-RVA([uint32] $rva) {
        foreach ($section in $sections) {
            if ($rva -ge $section.VA -and $rva -lt ($section.VA + $section.Size)) { return [int]($section.Raw + $rva - $section.VA) }
        }
        if ($rva -lt $optional) { return [int] $rva }
        throw "Unmapped PE RVA $rva : $path"
    }
    function Read-ASCIIZ([int] $offset) {
        $end = $offset
        while ($end -lt $bytes.Length -and $bytes[$end] -ne 0) { $end++ }
        return [System.Text.Encoding]::ASCII.GetString($bytes, $offset, $end - $offset)
    }
    $names = @()
    $importRva = [BitConverter]::ToUInt32($bytes, $dataDirectory + 8)
    if ($importRva -ne 0) {
        $offset = Convert-RVA $importRva
        while ([BitConverter]::ToUInt32($bytes, $offset + 12) -ne 0) {
            $names += Read-ASCIIZ (Convert-RVA ([BitConverter]::ToUInt32($bytes, $offset + 12)))
            $offset += 20
        }
    }
    $delayRva = [BitConverter]::ToUInt32($bytes, $dataDirectory + 13 * 8)
    if ($delayRva -ne 0) {
        $offset = Convert-RVA $delayRva
        while ([BitConverter]::ToUInt32($bytes, $offset + 4) -ne 0) {
            $attributes = [BitConverter]::ToUInt32($bytes, $offset)
            $nameRva = [BitConverter]::ToUInt32($bytes, $offset + 4)
            if (($attributes -band 1) -eq 0) { throw "VA-based delay imports are unsupported: $path" }
            $names += Read-ASCIIZ (Convert-RVA $nameRva)
            $offset += 32
        }
    }
    return $names | Select-Object -Unique
}

$available = @{}
Get-ChildItem -LiteralPath $qemuSource -File | ForEach-Object { $available[$_.Name.ToLowerInvariant()] = $_.FullName }
$pending = [System.Collections.Generic.Queue[string]]::new()
$pending.Enqueue('qemu-system-x86_64.exe')
$pending.Enqueue('qemu-img.exe')
$selected = @{}
$systemLibraries = [System.Collections.Generic.HashSet[string]]::new()
while ($pending.Count -gt 0) {
    $name = $pending.Dequeue().ToLowerInvariant()
    if ($selected.ContainsKey($name)) { continue }
    if (-not $available.ContainsKey($name)) {
        if ($name.StartsWith('api-ms-win-') -or $name.StartsWith('ext-ms-win-') -or (Test-Path -LiteralPath (Join-Path "$env:SystemRoot\System32" $name))) {
            [void] $systemLibraries.Add($name)
            continue
        }
        throw "Missing QEMU PE dependency: $name"
    }
    $selected[$name] = $available[$name]
    foreach ($dependency in @(Read-PEImports $available[$name])) { $pending.Enqueue($dependency) }
}
foreach ($path in $selected.Values) { Copy-Item -LiteralPath $path -Destination $qemuTarget -Force }
# QEMU's runtime-loaded module tree is explicit even when the current package
# statically links the block and device implementations.
$moduleSource = Join-Path $qemuSource 'lib\qemu'
if (Test-Path -LiteralPath $moduleSource) {
    New-Item -ItemType Directory -Force -Path (Join-Path $qemuTarget 'lib') | Out-Null
    Copy-Item -LiteralPath $moduleSource -Destination (Join-Path $qemuTarget 'lib') -Recurse -Force
}
$shareTarget = Join-Path $qemuTarget 'share'
New-Item -ItemType Directory -Force -Path $shareTarget | Out-Null
Get-ChildItem -LiteralPath (Join-Path $qemuSource 'share') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $shareTarget -Force }
foreach ($name in @('firmware', 'dtb', 'keymaps')) {
    $directory = Join-Path $qemuSource "share\$name"
    if (Test-Path -LiteralPath $directory) { Copy-Item -LiteralPath $directory -Destination $shareTarget -Recurse -Force }
}
foreach ($name in @('COPYING', 'COPYING.LIB')) { Copy-Item -LiteralPath (Join-Path $qemuSource $name) -Destination $qemuTarget -Force }
$files = @(Get-ChildItem -LiteralPath $qemuTarget -File -Recurse)
$bytes = ($files | Measure-Object -Property Length -Sum).Sum
$report = [ordered]@{
    schema = 1
    source = $qemuSource
    destination = $qemuTarget
    pe_closure = @($selected.Keys | Sort-Object)
    system_libraries = @($systemLibraries | Sort-Object)
    kept_resources = @('share root firmware files', 'firmware', 'dtb', 'keymaps', 'upstream licenses', 'dynamic modules when present')
    excluded_resources = @('doc', 'man', 'locale', 'icons', 'applications', 'unused system targets')
    files = $files.Count
    bytes = $bytes
}
$report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $taskRoot 'reports\runtime-qemu.json') -Encoding UTF8
Write-Output "QEMU selected $($selected.Count) PE files; $($files.Count) total files; $bytes bytes"
