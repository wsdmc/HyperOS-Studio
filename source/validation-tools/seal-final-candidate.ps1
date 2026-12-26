param([string]$Output, [string]$HostExe, [string]$Runtime,
      [string]$ExpectedRuntime = 'op13-rust-runtime-20261116-zstd-guest-07',
      [string]$ResultName = 'package-guest07-final05-result.json')
$ErrorActionPreference = 'Stop'
$op13Task = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$op13Host = if ($HostExe) { [IO.Path]::GetFullPath($HostExe) } else { Join-Path $op13Task 'validation/host-release-final-05/op13-desktop.exe' }
$op13Runtime = if ($Runtime) { [IO.Path]::GetFullPath($Runtime) } else { Join-Path $op13Task 'runtime-candidate-dolby107' }
if (-not $Output) { $Output = Join-Path $op13Task ('validation/package-guest07-final05-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '/HyperOS Studio.exe') }
$op13Output = [IO.Path]::GetFullPath($Output)
if (-not $op13Output.StartsWith((Join-Path $op13Task 'validation') + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Candidate seal output must stay in isolated validation.' }
if (Test-Path -LiteralPath $op13Output) { throw 'Candidate package output must be new.' }
$op13Manifest = Get-Content -LiteralPath (Join-Path $op13Runtime 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($op13Manifest.build_id -ne $ExpectedRuntime -or $op13Manifest.patch_versions.privacy_security -notmatch 'recipe 11' -or $op13Manifest.phases.Count -ne 20) { throw 'Unexpected candidate runtime.' }
if ($ExpectedRuntime -eq 'op13-rust-runtime-20261116-zstd-guest-07' -and ($op13Manifest.dolby107_integration.code_version -ne '1.0.7' -or $op13Manifest.dolby107_integration.migration_fixture_exit_code -ne 0)) { throw 'Guest07 requires verified Dolby migration integration.' }
if ([IO.Path]::GetFileName($ResultName) -ne $ResultName -or -not $ResultName.EndsWith('.json')) { throw 'ResultName must be a JSON filename.' }
New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($op13Output)) | Out-Null
$op13Arguments = @('package','--source',$op13Runtime,'--output',$op13Output) | ForEach-Object { '"' + $_.Replace('"','\"') + '"' }
$op13Watch = [Diagnostics.Stopwatch]::StartNew()
$op13LogPrefix = [IO.Path]::GetFileNameWithoutExtension($ResultName)
$op13Process = Start-Process -FilePath $op13Host -ArgumentList $op13Arguments -WorkingDirectory $op13Task -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $PSScriptRoot ($op13LogPrefix + '-stdout.log')) -RedirectStandardError (Join-Path $PSScriptRoot ($op13LogPrefix + '-stderr.log'))
$op13Handle = $op13Process.Handle
while (-not $op13Process.WaitForExit(1000)) { if ($op13Watch.Elapsed.TotalSeconds -gt 120) { throw 'Candidate seal exceeded 120 seconds.' } }
$op13Watch.Stop()
if ($op13Process.ExitCode -ne 0) { throw ('Candidate seal failed: ' + $op13Process.ExitCode) }
$op13Bytes = (Get-Item -LiteralPath $op13Output).Length
if ($op13Bytes -ge 4294967296) { throw 'Package exceeds Windows executable loading limit.' }
$op13Result = [ordered]@{output=$op13Output; host=$op13Host; host_bytes=(Get-Item -LiteralPath $op13Host).Length; runtime_build_id=$op13Manifest.build_id; package_bytes=$op13Bytes; exit_code=$op13Process.ExitCode; seconds=$op13Watch.Elapsed.TotalSeconds; inventory_manifest_bytes=(Get-Item -LiteralPath (Join-Path $op13Runtime 'manifest.json')).Length; validation_status='Awaiting packed-executable launch and full ROM completion; final components frozen.'}
[IO.File]::WriteAllText((Join-Path $PSScriptRoot $ResultName), ($op13Result | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
$op13Result | ConvertTo-Json -Depth 5
