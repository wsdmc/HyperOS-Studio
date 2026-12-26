# Oplus Health instantaneous-current conversion

This opt-in hardware feature reads the current vendor/bin/hw/android.hardware.health-service.qti from the ROM worktree and dynamically rebuilds the patch. It converts dump, periodic HealthInfo and getProperty(id=2) from mA/discharge-positive to uA/charge-positive, using -1000. The common reader, unrelated properties and unsupported average-current capability retain their original behavior.

The device runner supplies OP13_HEALTH_CURRENT_PROFILE_FILE with the explicit hardware contract. OP13_HEALTH_CURRENT_RECORD_DIR may store patch/build records outside both project and port. Dependencies are Python 3 capstone/pyelftools and the existing toolchain resolver's NDK ARM64 Android 33 clang. port_main.sh loads apply.sh.

The health phase runs after native-runtime and before log-repairs/final policy. Health's lifecycle and unit contract are separate from MiCharge UI, Oplus charger and logging; a property or UI change cannot correct this API mismatch. The module preserves existing path, uid/gid/mode/xattrs and contexts/fsconfig. No hot-install scripts or additional product SELinux permissions are included.

The current ELF is located through strings, xrefs, field flow, property ID and unwind ranges, without old-address fallback. PAC stays enabled. A 64-bit multiplication detects int32 overflow. Unknown structure or non-owned changes are rejected; the owned trailer permits restoring the original semantics and rebuilding with identical repeated output. An absent target warns and skips.

Core validation: 15 candidate and 14 delivery checks, plus five successful charging samples from the temporary device candidate. Unplugged discharge, Scene dual-battery power calibration and persistent-ROM cold boot remain unverified. The temporary nosuid_transition permission is not a product policy requirement. Future ELF versions are patched from current input only when their structure is supported.
