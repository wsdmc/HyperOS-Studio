param(
    [ValidateSet('tcg','whpx')][string] $Accelerator = 'tcg',
    [int] $MemoryMB = 3072,
    [int] $CPUs = 4,
    [string] $RunName = 'boot-minimal',
    [string] $RootImage = 'rootfs.squashfs'
)
$ErrorActionPreference = 'Stop'
$taskRoot = 'E:\MIO\OnePlus13-HyperOS4-work\isolated-research\rust-desktop-ui'
$runtimeRoot = Join-Path $taskRoot 'runtime'
$runRoot = Join-Path $taskRoot "runtime-build\$RunName"
if (Test-Path -LiteralPath $runRoot) { throw "Refusing to overwrite an existing diagnostic run: $runRoot" }
New-Item -ItemType Directory -Path $runRoot | Out-Null
$qemu = Join-Path $runtimeRoot 'qemu\qemu-system-x86_64.exe'
$qemuImage = Join-Path $runtimeRoot 'qemu\qemu-img.exe'
$workDisk = Join-Path $runRoot 'work.qcow2'
& $qemuImage create -f qcow2 $workDisk '2G'
if ($LASTEXITCODE -ne 0) { throw 'qemu-img create failed' }
$machine = if ($Accelerator -eq 'whpx') { 'q35,kernel-irqchip=off' } else { 'q35' }
$accelArg = if ($Accelerator -eq 'tcg') { 'tcg,thread=multi' } else { 'whpx' }
$arguments = @(
    '-machine', $machine,
    '-accel', $accelArg,
    '-cpu', 'max',
    '-m', $MemoryMB.ToString(),
    '-smp', $CPUs.ToString(),
    '-display', 'none',
    '-monitor', 'none',
    '-serial', 'stdio',
    '-no-reboot',
    '-kernel', (Join-Path $runtimeRoot 'vmlinuz'),
    '-initrd', (Join-Path $runtimeRoot 'initrd.gz'),
    '-append', 'console=ttyS0 panic=5 quiet op13.runtime_test=1',
    '-drive', "file=$(Join-Path $runtimeRoot $RootImage),format=raw,if=virtio,readonly=on",
    '-drive', "file=$workDisk,format=qcow2,if=virtio,discard=unmap,detect-zeroes=unmap",
    '-netdev', 'user,id=n0',
    '-device', 'virtio-net-pci,netdev=n0'
)
$arguments | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $runRoot 'qemu-arguments.json') -Encoding UTF8
$started = Get-Date
$ErrorActionPreference = 'Continue'
& $qemu @arguments 2>&1 | Tee-Object -FilePath (Join-Path $runRoot 'serial.log')
$exitCode = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
[ordered]@{
    accelerator = $Accelerator
    memory_mb = $MemoryMB
    cpus = $CPUs
    exit_code = $exitCode
    seconds = ((Get-Date) - $started).TotalSeconds
    work_disk_logical_bytes = (Get-Item -LiteralPath $workDisk).Length
    completed = (Get-Date).ToString('o')
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $runRoot 'host-result.json') -Encoding UTF8
exit $exitCode
