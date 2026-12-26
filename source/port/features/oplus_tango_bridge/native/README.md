# Fixed native Tango post-fs-data helper

This source replaces only the five-property and filesystem actions from the
user-selected `一加13-hyperos-tango转译.zip`. It contains no Magisk, KSU,
resetprop, translator replacement, device identity override, or arbitrary-key
runtime interface. The caller owns ROM integration and SELinux policy.

Build from source on every module execution:

```text
python native/build.py --ndk <framework-resolved-ndk> --output <stage>/op13-tango-postfs
```

`--ndk` is a build argument only. An explicit invalid NDK is rejected without
fallback. Without it, standard Android SDK/NDK environment locations are used.
The build picks the selected NDK's highest supported ARM64 API, capped at 35
and requiring at least 26. It produces a stripped static ARM64 executable with
16 KiB LOAD alignment, no PT_INTERP and no DT_NEEDED. r25c/API33 and
r29/API35 were both compiled and run offline. This is static EXEC, not PIE;
the attempted r29 static PIE failed before main in QEMU and was discarded.

Production runtime supports only no argument or `--fallback`. Any other
argument exits 64. No-argument mode has a five-second alarm bound.

Default mode updates exactly:

```text
ro.product.cpu.abilist64=arm64-v8a
ro.product.cpu.abilist32=armeabi-v7a,armeabi
ro.product.cpu.abilist=arm64-v8a,armeabi-v7a,armeabi
ro.vendor.mi_fake_32bit_support=true
ro.vendor.mi_support_zygote32_lazyload=false
```

All five must already exist. init derives the ABI properties before this
stage. If either flag is absent in the source profile, the integration RC must
create its final value using init's builtin `setprop` in the same
`post-fs-data` action before running this helper. Do not add these properties
to initial build.prop loading, change ro.zygote, or call property area init.

The helper resolves each context from the current property_info file,
validates its table/trie references, property-area mapping/file identity,
supported AOSP area header, existing short-value layout and old-value
whitelist, then remaps only the relevant areas plus properties_serial.
It calls the selected NDK's genuine Bionic `__system_property_update` and
checks target serial and readback. It never calls Add or writes private
property-layout fields directly. Existing correct values remain unchanged.
Writable views are restored read-only before exit.

Supported old ABI values are the current ARM64-only or ARM64/ARM32 modes;
the two flags accept only empty/true/false. Unknown values or missing keys
are rejected before any mutation. Failure after an update can leave a
partial five-key result; this is not a transaction.

After properties, fixed filesystem work creates /data/tango (0755), log and
pretrans_log (0777); chmods /dev/tango32 to 0666 if it exists; inspects binfmt
filesystem magic before mounting; and registers the reference ARM32 ELF
magic/mask, `/system_ext/bin/tango_translator`, POCF flags only if the handler
is absent. Existing handlers are left intact. The integration RC should
prepare and restorecon the three /data directories using existing framework
labels before `exec_start`. Filesystem errors return nonzero; unlike the
reference shell, this helper does not silently continue after every error.

`--fallback` checks /dev/socket/zygote_secondary. If absent it requests
`ctl.start=zygote_mi_secondary` through Bionic property service, with a
two-second alarm. Run this only as an asynchronous class late_start oneshot
service. Never use exec_start for fallback: init must remain available to
consume the property-service request. The primary mode uses no property
service socket and sends no synthetic property events.

Bionic assumes a single writer for each area's dirty backup and for global
serial updates. Avoiding Add removes concurrent trie allocation, and these
already-existing ro.* keys are rejected by ordinary init setters. The
helper remains a short boot-time operation; it is not proven race-free
against a second writer to the same context or global serial. The offline
multi-context observation is evidence of a working sample, not a guarantee.

Cold boot, actual SELinux transitions, zygote startup, ARM32 app execution
and installation still require parent integration and device verification.
No phone operation was used to validate this source.
