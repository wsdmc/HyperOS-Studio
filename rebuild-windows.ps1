param(
    [ValidateSet('Check', 'Build', 'Test', 'Package')]
    [string]$Action = 'Build',
    [string]$OutputDirectory = '',
    [string]$PackageOutputPath = ''
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$backupRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
$appDirectory = Join-Path $backupRoot 'source\app'
$rustDirectory = Join-Path $backupRoot 'offline-build\rust-toolchain'
$rustBin = Join-Path $rustDirectory 'bin'
$rustTargetBin = Join-Path $rustDirectory 'lib\rustlib\x86_64-pc-windows-gnu\bin'
$rustLinkerBin = Join-Path $rustTargetBin 'self-contained'
$mingwBin = Join-Path $backupRoot 'offline-build\mingw64\bin'
$vendorDirectory = Join-Path $backupRoot 'offline-build\cargo-vendor'
$runtimeDirectory = Join-Path $backupRoot 'runtime\op13-rust-runtime-20261220-win-native-02'
$cargoExe = Join-Path $rustBin 'cargo.exe'
$rustcExe = Join-Path $rustBin 'rustc.exe'
$linkerExe = Join-Path $rustLinkerBin 'x86_64-w64-mingw32-gcc.exe'
$requiredFiles = @(
    (Join-Path $appDirectory 'Cargo.toml'),
    (Join-Path $appDirectory 'Cargo.lock'),
    (Join-Path $appDirectory '.cargo\config.toml'),
    (Join-Path $appDirectory 'vendor\egui_glass\Cargo.toml'),
    (Join-Path $appDirectory 'vendor\tiny_http\Cargo.toml'),
    $cargoExe,
    $rustcExe,
    $linkerExe,
    (Join-Path $mingwBin 'dlltool.exe'),
    (Join-Path $mingwBin 'as.exe'),
    (Join-Path $runtimeDirectory 'manifest.json'),
    (Join-Path $runtimeDirectory 'tools\python\python.exe'),
    (Join-Path $runtimeDirectory 'tools\jdk\bin\java.exe'),
    (Join-Path $runtimeDirectory 'tools\bin\secilc.exe'),
    (Join-Path $runtimeDirectory 'tools\bin\policytool.exe'),
    (Join-Path $runtimeDirectory 'tools\bin\patchelf.exe'),
    (Join-Path $runtimeDirectory 'tools\erofs\mkfs.erofs.exe'),
    (Join-Path $runtimeDirectory 'usr\bin\bash.exe')
)
foreach ($required in $requiredFiles) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Missing bundled build input: $required" }
}
if (-not (Test-Path -LiteralPath $vendorDirectory -PathType Container)) { throw "Missing bundled Cargo vendor: $vendorDirectory" }
$manifest = Get-Content -LiteralPath (Join-Path $runtimeDirectory 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($manifest.build_id -ne 'op13-rust-runtime-20261220-win-native-02') { throw 'Bundled runtime identity differs from op13-rust-runtime-20261220-win-native-02.' }
$vendorCount = @(Get-ChildItem -LiteralPath $vendorDirectory -Directory -Force | Where-Object {
    Test-Path -LiteralPath (Join-Path $_.FullName 'Cargo.toml') -PathType Leaf
}).Count
$configuration = Get-Content -LiteralPath (Join-Path $appDirectory '.cargo\config.toml') -Raw -Encoding UTF8
if ($configuration -notmatch 'directory\s*=\s*"../../offline-build/cargo-vendor"' -or $configuration -notmatch 'offline\s*=\s*true') {
    throw 'Expected relative bundled vendor path and net.offline=true in app Cargo config.'
}
if ($Action -eq 'Check') {
    [ordered]@{
        backup = $backupRoot
        vendor_crates = $vendorCount
        runtime_build_id = $manifest.build_id
        required_files_present = $true
        cargo_config_relative = $true
        cargo_config_offline = $true
        compiler_or_cargo_executed = $false
    } | ConvertTo-Json
    return
}
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) { $OutputDirectory = Join-Path $backupRoot 'build-output' }
$outputRoot = [System.IO.Path]::GetFullPath($OutputDirectory)
if ($outputRoot -eq $appDirectory -or $outputRoot -eq $runtimeDirectory -or $outputRoot -eq $rustDirectory) {
    throw 'Build output must be separate from bundled inputs.'
}
[void][System.IO.Directory]::CreateDirectory($outputRoot)
$targetDirectory = Join-Path $outputRoot 'cargo-target'
$cargoStateDirectory = Join-Path $outputRoot 'cargo-home'
$tempDirectory = Join-Path $outputRoot 'tmp'
[void][System.IO.Directory]::CreateDirectory($cargoStateDirectory)
[void][System.IO.Directory]::CreateDirectory($tempDirectory)
$environmentNames = @(
    'PATH', 'CARGO_HOME', 'CARGO_TARGET_DIR', 'CARGO_NET_OFFLINE', 'RUSTC', 'RUSTDOC',
    'RUSTFLAGS', 'CARGO_ENCODED_RUSTFLAGS', 'RUSTC_WRAPPER', 'RUSTC_WORKSPACE_WRAPPER',
    'CARGO_BUILD_TARGET', 'CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER',
    'OP13_RUNTIME', 'RUSTUP_TOOLCHAIN', 'TEMP', 'TMP'
)
$environmentBefore = @{}
foreach ($environmentName in $environmentNames) {
    $environmentBefore[$environmentName] = [Environment]::GetEnvironmentVariable($environmentName, 'Process')
}
$commands = @()
$utf8 = [System.Text.UTF8Encoding]::new($false)
function ConvertTo-WindowsArgument {
    param([AllowEmptyString()][string]$Value)
    # CommandLineToArgvW rules: quote every argument; double backslashes before
    # a quote or the closing delimiter, retaining all other backslashes.
    $quoted = [System.Text.StringBuilder]::new()
    [void]$quoted.Append([char]34)
    $slashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq [char]92) { $slashes++; continue }
        if ($character -eq [char]34) {
            [void]$quoted.Append([char]92, (2 * $slashes + 1))
            [void]$quoted.Append([char]34)
        }
        else {
            if ($slashes -gt 0) { [void]$quoted.Append([char]92, $slashes) }
            [void]$quoted.Append($character)
        }
        $slashes = 0
    }
    if ($slashes -gt 0) { [void]$quoted.Append([char]92, (2 * $slashes)) }
    [void]$quoted.Append([char]34)
    return $quoted.ToString()
}
function Invoke-BundledTool {
    param([string]$Executable, [string[]]$Arguments, [switch]$WaitForProcess)
    $commandLine = $Executable + ' ' + ($Arguments -join ' ')
    Write-Output $commandLine
    # Windows PowerShell 5.1 wraps redirected native stderr as error records.
    # Cargo warnings still have exit code 0, so preserve their output and use
    # the process exit code to decide whether the bundled tool failed.
    $toolErrorPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        if ($WaitForProcess) {
            # PowerShell may return immediately for a GUI-subsystem EXE. Use
            # Process directly and wait for the actual package exit instead.
            $start = [System.Diagnostics.ProcessStartInfo]::new()
            $start.FileName = $Executable
            $start.Arguments = ($Arguments | ForEach-Object { ConvertTo-WindowsArgument $_ }) -join ' '
            $start.UseShellExecute = $false
            $start.CreateNoWindow = $true
            $start.RedirectStandardOutput = $true
            $start.RedirectStandardError = $true
            $start.StandardOutputEncoding = $utf8
            $start.StandardErrorEncoding = $utf8
            $start.WorkingDirectory = $appDirectory
            $process = [System.Diagnostics.Process]::new()
            $process.StartInfo = $start
            try {
                if (-not $process.Start()) { throw "Unable to start bundled tool: $Executable" }
                $stdout = $process.StandardOutput.ReadToEndAsync()
                $stderr = $process.StandardError.ReadToEndAsync()
                $process.WaitForExit()
                $exitCode = $process.ExitCode
                foreach ($captured in @($stdout.GetAwaiter().GetResult(), $stderr.GetAwaiter().GetResult())) {
                    if ($captured.Length -gt 0) { Write-Output $captured.TrimEnd() }
                }
            }
            finally { $process.Dispose() }
        }
        else {
            & $Executable @Arguments
            $exitCode = $LASTEXITCODE
        }
    }
    finally { $ErrorActionPreference = $toolErrorPreference }
    $script:commands += [pscustomobject]@{ executable = $Executable; arguments = $Arguments; exit_code = $exitCode; waited_for_process = [bool]$WaitForProcess }
    if ($exitCode -ne 0) { throw "Bundled tool exited $exitCode : $Executable" }
}
$asciiRepoLink = $null
try {
    foreach ($environmentName in @('RUSTFLAGS', 'CARGO_ENCODED_RUSTFLAGS', 'RUSTC_WRAPPER', 'RUSTC_WORKSPACE_WRAPPER', 'OP13_RUNTIME', 'RUSTUP_TOOLCHAIN')) {
        [Environment]::SetEnvironmentVariable($environmentName, $null, 'Process')
    }
    $compileRoot = $backupRoot
    $effectiveRustc = $rustcExe
    if ($backupRoot -match '[^\x00-\x7F]') {
        # Bundled GNU ld.exe uses ANSI fopen() on UTF-8 @response files; provide a temporary ASCII NTFS junction + sysroot shim.
        $junctionBase = if ($tempDirectory -notmatch '[^\x00-\x7F]') { $tempDirectory } else { [System.IO.Path]::GetTempPath().TrimEnd('\') }
        $candidateLink = Join-Path $junctionBase 'op13-ascii-src'
        if (Test-Path -LiteralPath $candidateLink) { [System.IO.Directory]::Delete($candidateLink, $false) }
        $null = & cmd.exe /c mklink /J "$candidateLink" "$backupRoot" 2>$null
        if (-not (Test-Path -LiteralPath $candidateLink)) {
            $fallbackBase = Join-Path ([Environment]::GetEnvironmentVariable('SystemDrive') + '\Users\Public') 'op13-ascii'
            [void][System.IO.Directory]::CreateDirectory($fallbackBase)
            $candidateLink = Join-Path $fallbackBase 'repo'
            if (Test-Path -LiteralPath $candidateLink) { [System.IO.Directory]::Delete($candidateLink, $false) }
            $null = & cmd.exe /c mklink /J "$candidateLink" "$backupRoot"
        }
        if (Test-Path -LiteralPath $candidateLink) {
            $asciiRepoLink = $candidateLink
            $compileRoot = $candidateLink
            $asciiSysroot = Join-Path $compileRoot 'offline-build\rust-toolchain'
            $asciiRustc = Join-Path $asciiSysroot 'bin\rustc.exe'
            $shimPath = Join-Path (Split-Path -Parent $candidateLink) 'op13-rustc-shim.exe'
            $shimSource = @"
using System;
using System.Diagnostics;
using System.Text;
class Op13RustcShim {
    static string Quote(string v) {
        var sb = new StringBuilder(); sb.Append('\"'); int s = 0;
        foreach (char c in v) {
            if (c == '\\') { s++; continue; }
            if (c == '\"') { sb.Append('\\', 2 * s + 1); sb.Append('\"'); }
            else { if (s > 0) sb.Append('\\', s); sb.Append(c); }
            s = 0;
        }
        if (s > 0) sb.Append('\\', 2 * s);
        sb.Append('\"'); return sb.ToString();
    }
    static int Main(string[] args) {
        var sb = new StringBuilder();
        sb.Append("--sysroot "); sb.Append(Quote(@"__SYSROOT__"));
        foreach (var a in args) { sb.Append(' '); sb.Append(Quote(a)); }
        var psi = new ProcessStartInfo(@"__RUSTC__", sb.ToString()) { UseShellExecute = false };
        using (var p = Process.Start(psi)) { p.WaitForExit(); return p.ExitCode; }
    }
}
"@.Replace('__SYSROOT__', $asciiSysroot).Replace('__RUSTC__', $asciiRustc)
            if (Test-Path -LiteralPath $shimPath) { Remove-Item -LiteralPath $shimPath -Force }
            Add-Type -TypeDefinition $shimSource -OutputAssembly $shimPath -OutputType ConsoleApplication
            $effectiveRustc = $shimPath
        }
    }
    $compileAppDir = Join-Path $compileRoot 'source\app'
    $compileRustDir = Join-Path $compileRoot 'offline-build\rust-toolchain'
    $compileRustBin = Join-Path $compileRustDir 'bin'
    $compileRustTargetBin = Join-Path $compileRustDir 'lib\rustlib\x86_64-pc-windows-gnu\bin'
    $compileRustLinkerBin = Join-Path $compileRustTargetBin 'self-contained'
    $compileMingwBin = Join-Path $compileRoot 'offline-build\mingw64\bin'
    $compileCargoExe = Join-Path $compileRustBin 'cargo.exe'
    $compileLinkerExe = Join-Path $compileRustLinkerBin 'x86_64-w64-mingw32-gcc.exe'

    $env:PATH = $compileMingwBin + ';' + $compileRustBin + ';' + $compileRustTargetBin + ';' + $compileRustLinkerBin + ';' + $environmentBefore['PATH']
    $env:CARGO_HOME = $cargoStateDirectory
    $env:CARGO_TARGET_DIR = $targetDirectory
    $env:TEMP = $tempDirectory
    $env:TMP = $tempDirectory
    $env:CARGO_NET_OFFLINE = 'true'
    $env:CARGO_BUILD_TARGET = 'x86_64-pc-windows-gnu'
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = $compileLinkerExe
    $env:RUSTC = $effectiveRustc
    $env:RUSTDOC = Join-Path $compileRustBin 'rustdoc.exe'
    Push-Location -LiteralPath $compileAppDir
    try {
        Invoke-BundledTool -Executable $rustcExe -Arguments @('--version', '--verbose')
        Invoke-BundledTool -Executable $compileCargoExe -Arguments @('--version')
        if ($Action -eq 'Test') {
            Invoke-BundledTool -Executable $compileCargoExe -Arguments @('test', '--release', '--locked', '--offline', '--target', 'x86_64-pc-windows-gnu')
        }
        else {
            Invoke-BundledTool -Executable $compileCargoExe -Arguments @('build', '--release', '--locked', '--offline', '--target', 'x86_64-pc-windows-gnu')
            if ($Action -eq 'Package') {
                $hostExe = Join-Path $targetDirectory 'x86_64-pc-windows-gnu\release\op13-desktop.exe'
                $packedExe = if ([string]::IsNullOrWhiteSpace($PackageOutputPath)) {
                    Join-Path $outputRoot 'HyperOS Studio rebuilt.exe'
                } else { [System.IO.Path]::GetFullPath($PackageOutputPath) }
                if (Test-Path -LiteralPath $packedExe) { throw "Choose a new output directory; package already exists: $packedExe" }
                Invoke-BundledTool -Executable $hostExe -Arguments @('package', '--source', $runtimeDirectory, '--output', $packedExe) -WaitForProcess
            }
        }
    }
    finally { Pop-Location }
    $result = [ordered]@{
        completed_at = [DateTime]::UtcNow.ToString('o')
        action = $Action
        vendor_crates = $vendorCount
        runtime_build_id = $manifest.build_id
        offline = $true
        output = $outputRoot
        commands = $commands
        byte_identical_rebuild_claimed = $false
    }
    [System.IO.File]::WriteAllText((Join-Path $outputRoot 'rebuild-result.json'), ($result | ConvertTo-Json -Depth 6) + [Environment]::NewLine, $utf8)
}
finally {
    if ($null -ne $asciiRepoLink -and (Test-Path -LiteralPath $asciiRepoLink)) {
        try { [System.IO.Directory]::Delete($asciiRepoLink, $false) } catch {}
    }
    foreach ($environmentName in $environmentNames) {
        [Environment]::SetEnvironmentVariable($environmentName, $environmentBefore[$environmentName], 'Process')
    }
}
