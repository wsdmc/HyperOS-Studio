[CmdletBinding()]
param(
    [string]$InstanceId,
    [switch]$Apply
)

# Default: inspect the Windows cache only. No ADB, USB reset or driver changes.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module PnpDevice

function Get-DeviceText([string]$Id, [string]$Key) {
    $property = Get-PnpDeviceProperty -InstanceId $Id -KeyName $Key -ErrorAction Stop
    return [string]$property.Data
}

$devices = @(Get-PnpDevice -PresentOnly | Where-Object {
    $_.InstanceId -match '^USB\\VID_22D9&' -and
    (-not $InstanceId -or $_.InstanceId -eq $InstanceId)
})
if ($InstanceId -and $devices.Count -ne 1) {
    throw 'The selected connected Oplus USB device was not found. Nothing changed.'
}
$plan = @()
foreach ($device in $devices) {
    # Repair only the known obsolete name, never an arbitrary user-defined name.
    if ($device.FriendlyName -notmatch '^(?:OnePlus\s*15|\u4e00\u52a0\s*15)$') { continue }
    $reported = Get-DeviceText $device.InstanceId 'DEVPKEY_Device_BusReportedDeviceDesc'
    if ([string]::IsNullOrWhiteSpace($reported) -or
        $reported -match '^(?:OnePlus\s*15|\u4e00\u52a0\s*15)$' -or
        $reported -match '[\x00-\x1f]') {
        throw 'The USB bus still reports the obsolete name, or reports no valid name. Audit the ROM first.'
    }
    $plan += [pscustomobject]@{
        InstanceId = $device.InstanceId
        CachedName = $device.FriendlyName
        BusReportedName = $reported
        Changed = $false
    }
}

if ($Apply -and $plan.Count) {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Updating the Windows PnP cache requires an Administrator PowerShell. Rerun this script with -Apply there. Nothing changed.'
    }
    if (-not ('PortUsbName.Native' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace PortUsbName {
    public static class Native {
        [StructLayout(LayoutKind.Sequential)]
        public struct Key { public Guid fmtid; public uint pid; }
        [DllImport("cfgmgr32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern uint CM_Locate_DevNodeW(out uint device, string id, uint flags);
        [DllImport("cfgmgr32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern uint CM_Set_DevNode_PropertyW(uint device, ref Key key,
            uint propertyType, byte[] buffer, uint bytes, uint flags);
        public static void SetName(string id, string name) {
            uint device;
            uint result = CM_Locate_DevNodeW(out device, id, 0);
            if (result != 0) throw new InvalidOperationException("Locate failed: CONFIGRET=" + result);
            Key key = new Key { fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"), pid = 14 };
            byte[] value = System.Text.Encoding.Unicode.GetBytes(name + "\0");
            result = CM_Set_DevNode_PropertyW(device, ref key, 0x12, value, (uint)value.Length, 0);
            if (result != 0) throw new InvalidOperationException("Name update failed: CONFIGRET=" + result);
        }
    }
}
'@
    }
    foreach ($item in $plan) {
        # Recheck the exact instance immediately before changing its one property.
        $reported = Get-DeviceText $item.InstanceId 'DEVPKEY_Device_BusReportedDeviceDesc'
        $cached = Get-DeviceText $item.InstanceId 'DEVPKEY_Device_FriendlyName'
        if ($reported -ne $item.BusReportedName -or $cached -ne $item.CachedName) {
            throw 'Device identity changed since inspection. Nothing was written to this device.'
        }
        [PortUsbName.Native]::SetName($item.InstanceId, $reported)
        if ((Get-DeviceText $item.InstanceId 'DEVPKEY_Device_FriendlyName') -ne $reported) {
            throw 'Windows did not return the requested friendly name after the update.'
        }
        $item.Changed = $true
    }
}
[pscustomobject]@{ Mode = $(if ($Apply) { 'apply' } else { 'audit' }); Devices = $plan } |
    ConvertTo-Json -Depth 4
