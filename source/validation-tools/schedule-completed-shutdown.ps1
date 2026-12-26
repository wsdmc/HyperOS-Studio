# Root invokes this only after review, final delivery and the saved handoff.
$ErrorActionPreference = 'Stop'
$op13Task = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$op13DeliveryRoot = 'E:/MIO/out/OnePlus13-HyperOS4-Rust-Desktop'
$op13RuntimeId = 'op13-rust-runtime-20261116-zstd-guest-08'
$op13Final = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'final-delivery-result.json') -Encoding UTF8 -Raw | ConvertFrom-Json
$op13Delivery = Get-Content -LiteralPath (Join-Path $op13DeliveryRoot 'DELIVERY.json') -Encoding UTF8 -Raw | ConvertFrom-Json
$op13Handoff = Join-Path $PSScriptRoot 'FINAL-HANDOFF.md'
if ($op13Final.success -ne $true -or $op13Final.full_rom_complete -ne $true -or
    $op13Final.runtime_build_id -ne $op13RuntimeId -or $op13Delivery.runtime_build_id -ne $op13RuntimeId -or
    $op13Delivery.owner -ne 'op13-rust-desktop' -or $op13Delivery.status -ne 'completed' -or
    $op13Delivery.rom.success -ne $true -or $op13Delivery.rom.runtime_build_id -ne $op13RuntimeId -or
    -not $op13Final.job_id -or $op13Final.job_id -ne $op13Delivery.rom.job_id -or
    [IO.Path]::GetFullPath($op13Final.delivery) -ne [IO.Path]::GetFullPath($op13DeliveryRoot) -or
    $op13Final.package_bytes -ne $op13Delivery.executable.logical_bytes -or
    $op13Final.shutdown_requested -ne $true -or $op13Delivery.shutdown_requested -ne $true -or
    $op13Final.shutdown_owner -ne 'root' -or $op13Delivery.shutdown_owner -ne 'root' -or
    -not (Test-Path -LiteralPath $op13Handoff -PathType Leaf)) {
    throw 'Final reviewed delivery and saved handoff are required before shutdown'
}
$op13TaskPrefix = $op13Task.TrimEnd([char[]]@('\', '/')) + [IO.Path]::DirectorySeparatorChar
$op13DeliveryPrefix = [IO.Path]::GetFullPath($op13DeliveryRoot).TrimEnd([char[]]@('\', '/')) + [IO.Path]::DirectorySeparatorChar
$op13Owned = @(Get-CimInstance Win32_Process -Filter "Name = 'qemu-system-x86_64.exe' OR Name = 'op13-desktop.exe' OR Name = 'HyperOS-Studio.exe' OR Name = 'HyperOS Studio.exe'" | Where-Object {
    $_.ExecutablePath -and ([IO.Path]::GetFullPath($_.ExecutablePath).StartsWith($op13TaskPrefix, [StringComparison]::OrdinalIgnoreCase) -or
                           [IO.Path]::GetFullPath($_.ExecutablePath).StartsWith($op13DeliveryPrefix, [StringComparison]::OrdinalIgnoreCase))
})
if ($op13Owned.Count) { throw 'This task still has an application or build process running' }
$op13Command = Join-Path $env:SystemRoot 'System32/shutdown.exe'
$op13Started = Get-Date
$op13Output = & $op13Command /s /t 60 /c 'HyperOS Studio build, validation, review and delivery completed.' 2>&1
$op13Code = $LASTEXITCODE
$op13Record = [ordered]@{
    requested_by_user=$true
    scheduled=($op13Code -eq 0)
    command=@($op13Command,'/s','/t','60','/c','HyperOS Studio build, validation, review and delivery completed.')
    exit_code=$op13Code
    output=($op13Output | Out-String)
    scheduled_at=$op13Started.ToString('o')
    expected_shutdown_at=$op13Started.AddSeconds(60).ToString('o')
    completed_delivery=$op13DeliveryRoot
    runtime_build_id=$op13RuntimeId
    job_id=$op13Final.job_id
    owner='root'
    handoff=$op13Handoff
}
$op13Json = $op13Record | ConvertTo-Json -Depth 5
$op13Utf8 = [Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'shutdown-schedule-result.json'),$op13Json,$op13Utf8)
[IO.File]::WriteAllText((Join-Path $op13DeliveryRoot 'SHUTDOWN.json'),$op13Json,$op13Utf8)
if ($op13Code -eq 0) {
    $op13Delivery.shutdown_scheduled = $true
    $op13Delivery | Add-Member -NotePropertyName shutdown_record -NotePropertyValue 'SHUTDOWN.json' -Force
    [IO.File]::WriteAllText((Join-Path $op13DeliveryRoot 'DELIVERY.json'),($op13Delivery | ConvertTo-Json -Depth 100),$op13Utf8)
    $op13Final.shutdown_scheduled = $true
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'final-delivery-result.json'),($op13Final | ConvertTo-Json -Depth 30),$op13Utf8)
    [IO.File]::AppendAllText((Join-Path $op13Task 'STATE.md'),("`r`nShutdown scheduled at " + $op13Started.ToString('o') + '; exit 0; delay 60 seconds; see reports/shutdown-schedule-result.json.'),$op13Utf8)
}
$op13Json
exit $op13Code
