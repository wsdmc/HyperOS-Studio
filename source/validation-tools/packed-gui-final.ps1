param([string]$Exe, [string]$Cache)
$ErrorActionPreference = 'Stop'
$op13Task = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$op13Run = Join-Path $op13Task ('validation/packed-gui-final-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $op13Run | Out-Null
$op13Names = @('PATH','OP13_RUNTIME','OP13_UI_CAPTURE_DIR','OP13_UI_TEST_SIZE','OP13_UI_TEST_ZOOM','OP13_UI_RENDERER','OP13_UI_SETTINGS_PATH','OP13_UI_TEST_BACKGROUND','OP13_UI_TEST_APPEARANCE')
$op13Previous = @{}
foreach ($op13Name in $op13Names) { $op13Previous[$op13Name] = [Environment]::GetEnvironmentVariable($op13Name, 'Process') }
$op13Success = $false
$op13Failure = $null
$op13Frames = @()
try {
    [Environment]::SetEnvironmentVariable('PATH', '', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_RUNTIME', $null, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_CAPTURE_DIR', $op13Run, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_SIZE', '1320x740', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_ZOOM', '1.0', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_RENDERER', 'wgpu', 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_SETTINGS_PATH', (Join-Path $op13Run 'ui.json'), 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_BACKGROUND', $null, 'Process')
    [Environment]::SetEnvironmentVariable('OP13_UI_TEST_APPEARANCE', $null, 'Process')
    $op13Args = @('gui','--smoke','--out',(Join-Path $op13Run 'output'),'--cache',$Cache) | ForEach-Object { '"' + $_.Replace('"','\"') + '"' }
    $op13Watch = [Diagnostics.Stopwatch]::StartNew()
    $op13Process = Start-Process -FilePath $Exe -ArgumentList $op13Args -WorkingDirectory $op13Run -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $op13Run 'stdout.log') -RedirectStandardError (Join-Path $op13Run 'stderr.log')
    $op13Handle = $op13Process.Handle
    while (-not $op13Process.WaitForExit(1000)) { if ($op13Watch.Elapsed.TotalSeconds -gt 45) { throw 'Packed idle GUI exceeded its expected self-close time.' } }
    $op13Watch.Stop()
    if ($op13Process.ExitCode -ne 0) { throw ('Packed GUI failed: ' + $op13Process.ExitCode) }
    $op13Frames = @(Get-ChildItem -LiteralPath $op13Run -Filter 'gui-*.json' -File | ForEach-Object {
        $op13Frame = Get-Content -LiteralPath $_.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        $op13Png = [IO.Path]::ChangeExtension($_.FullName, '.png')
        if ($op13Frame.state -ne 'idle' -or -not $op13Frame.glass -or $op13Frame.log_rows_received -ne 0 -or -not (Test-Path -LiteralPath $op13Png -PathType Leaf)) { throw 'Packed GUI did not produce the expected real idle glass framebuffer.' }
        [ordered]@{ png=$op13Png; metadata=$_.FullName; renderer=$op13Frame.renderer; size=$op13Frame.framebuffer_size; glass=$op13Frame.glass }
    })
    if ($op13Frames.Count -eq 0) { throw 'Packed GUI returned no framebuffer.' }
    if (Test-Path -LiteralPath (Join-Path $op13Run 'output/job.json')) { throw 'Idle GUI unexpectedly created a build job.' }
    $op13Success = $true
} catch { $op13Failure = $_.Exception.Message }
finally {
    foreach ($op13Name in $op13Names) { [Environment]::SetEnvironmentVariable($op13Name, $op13Previous[$op13Name], 'Process') }
    $op13Result = [ordered]@{ success=$op13Success; failure=$op13Failure; executable=[IO.Path]::GetFullPath($Exe); empty_path=$true; external_runtime=$false; frames=$op13Frames; exit_code=$(if ($op13Process -and $op13Process.HasExited) { $op13Process.ExitCode } else { $null }); seconds=$(if ($op13Watch) {$op13Watch.Elapsed.TotalSeconds} else {$null}); scope='One final packed native GUI launch and real framebuffer; earlier appearance, DPI, media and engine acceptance are reused.' }
    [IO.File]::WriteAllText((Join-Path $op13Run 'result.json'), ($op13Result | ConvertTo-Json -Depth 7), [Text.UTF8Encoding]::new($false))
    $op13Result | ConvertTo-Json -Depth 7
}
if (-not $op13Success) { throw $op13Failure }
