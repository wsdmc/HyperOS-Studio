param(
    [string]$StagePath = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui\validation\complete-source-final10-20261117',
    [string]$OriginalToolchainPath = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui\toolchain'
)
$ErrorActionPreference = 'Stop'
$stage = [System.IO.Path]::GetFullPath($StagePath)
$original = [System.IO.Path]::GetFullPath($OriginalToolchainPath)
if (-not (Test-Path -LiteralPath (Join-Path $stage 'source\app\Cargo.lock') -PathType Leaf)) {
    throw 'Expected complete-source staging directory with frozen app Cargo.lock.'
}
$offline = Join-Path $stage 'offline-build'
[void][System.IO.Directory]::CreateDirectory($offline)
$plans = @(
    [pscustomobject]@{ Name = 'rust-toolchain'; Source = Join-Path $original 'rustup\toolchains\stable-x86_64-pc-windows-gnu' },
    [pscustomobject]@{ Name = 'mingw64'; Source = Join-Path $original 'mingw64' }
)
$copyRows = @()
foreach ($plan in $plans) {
    $destination = Join-Path $offline $plan.Name
    if (Test-Path -LiteralPath $destination) { throw "Use a new destination: $destination" }
    if (-not (Test-Path -LiteralPath $plan.Source -PathType Container)) { throw "Source unavailable: $($plan.Source)" }
    $copyOutput = & robocopy.exe $plan.Source $destination /E /COPY:DAT /DCOPY:DAT /SL /SJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP 2>&1
    $copyExit = $LASTEXITCODE
    if ($copyExit -ge 8) { $copyOutput | Write-Output; throw "Toolchain copy failed with robocopy exit $copyExit" }
    $originalFiles = @(Get-ChildItem -LiteralPath $plan.Source -Recurse -Force -File)
    $copiedFiles = @(Get-ChildItem -LiteralPath $destination -Recurse -Force -File)
    $expectedByName = @{}
    $originBytes = [long]0
    foreach ($file in $originalFiles) {
        $relative = $file.FullName.Substring($plan.Source.TrimEnd('\').Length + 1)
        $expectedByName[$relative] = $file.Length
        $originBytes += $file.Length
    }
    $different = @()
    $copiedBytes = [long]0
    foreach ($file in $copiedFiles) {
        $relative = $file.FullName.Substring($destination.TrimEnd('\').Length + 1)
        $copiedBytes += $file.Length
        if (-not $expectedByName.ContainsKey($relative) -or $expectedByName[$relative] -ne $file.Length) {
            $different += $relative
        }
        [void]$expectedByName.Remove($relative)
    }
    if ($expectedByName.Count -or $different.Count) { throw 'Copied toolchain names or lengths differ; inspect isolated destination.' }
    $copyRows += [pscustomobject][ordered]@{
        name = $plan.Name
        original = $plan.Source
        destination = "offline-build/$($plan.Name)"
        original_files = $originalFiles.Count
        files = $copiedFiles.Count
        logical_bytes = $copiedBytes
        original_logical_bytes = $originBytes
        robocopy_exit_code = $copyExit
        name_length_comparison_equal = $true
        reparse_entries = @($copiedFiles | Where-Object { $_.Attributes -band [System.IO.FileAttributes]::ReparsePoint } | ForEach-Object {
            [pscustomobject]@{ path = $_.FullName.Substring($destination.TrimEnd('\').Length + 1).Replace('\','/'); target = $_.Target }
        })
    }
}
$packageRecord = Join-Path $original 'mingw-packages.json'
if (Test-Path -LiteralPath $packageRecord -PathType Leaf) {
    Copy-Item -LiteralPath $packageRecord -Destination (Join-Path $offline 'mingw-packages-original.json')
}
$copyReport = [ordered]@{
    copied_at = [DateTime]::UtcNow.ToString('o')
    scope = 'Full existing Rust toolchain and MinGW trees; file names and lengths checked without hashes. No Cargo or compilers executed.'
    rustup_proxy_copied = $false
    copies = $copyRows
}
$copyJson = $copyReport | ConvertTo-Json -Depth 7
[System.IO.File]::WriteAllText((Join-Path $offline 'toolchain-copy-inventory.json'), $copyJson + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
$copyJson
