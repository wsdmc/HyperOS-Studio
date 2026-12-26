# OnePlus 13 native FOD / LTPO loader

This explicit OnePlus 13 entry does not run the parent OnePlus 15 144/165 Hz policy. All added KO files reside in `/system/fixko`.

The only init service is disabled / oneshot and starts on `sys.boot_completed=1`. The shell repeats this boot-complete wait, accepts the `6.6.*` kernel family, waits at most 50 x 0.1 seconds for `oplus_bsp_tp_notify` when FOD is absent, then attempts FOD followed by LTPO. LTPO arguments are `min_fps=60 delay_ms=350 apply_on_load=1`. A failed FOD still permits the subsequent LTPO attempt, matching the reference order; errors produce exit 1. Init prevents simultaneous instances of the named service, replacing the application's flock requirement.

The supplied C source registers a kretprobe on `oplus_adfr_status_reset`. Each return schedules one delayed setter call after 350 ms; there is no periodic poll. The reference apply-on-load call is retained. The existing 60/90/120 manual and intelligent maximum-120 policy remains owned by the main integration; this module restores only the driver minimum of 60.

Prebuilts are byte-identical to `devices/oneplus13/sources/op13-hyperos-fix/app/src/main/assets`, commit `9e0bb4eafcda3564de815778b55fce6cd99476e8`. All 11 FOD and 18 LTPO `__versions` import CRCs match stock C17 consumers. The local source default is changed from 1 to 60. A real DDK build completed with exit 0 but emitted empty `__versions`, so that build is not installed. The shipped prebuilt's default 1 is explicitly overridden by the loader. No CRC or vermagic was altered, and no kernel minor-version gate was added.

FOD creates the `op13_fod_bridge` input device and mirrors the touch notifier's down/up as KEY_F5. A separate framework patch consumes it. This loader has no LSP, root-manager, or kmsg fallback.

Install from port:

```bash
OP13_FIXKO_RECORD_DIR=/path/record bash features/fix_oplus_ltpo/native/apply_native.sh /path/project
```

Requirements: ordinary `system/system` tree, existing system pack contexts/fsconfig and runtime `etc/selinux/plat_file_contexts`, Python 3 and tools.sh. The installer validates sources, destinations and all metadata merges before writing. It installs two KO files, load.sh and init RC, merges both runtime and pack contexts plus fsconfig, and is idempotent. Files are root:root 0644; the fixko directory is 0755.

The parent integration must merge `config/loader.cil` and run final Xiaomi secilc normal/debug compilation before packing. The dedicated `op13_fixko_loader` domain receives module_load only for `op13_fixko_file`, plus shell/toolbox execution, boot properties, proc/modules, sysfs directory lookup and logging permissions. The installer exports the fragment without independently modifying shared policy.

Source reproduction requires prepared 6.6 kernel source/output and an LLVM toolchain. Copy source/* into a separate module build directory, then run:

```bash
make -C "$KERNEL_SOURCE" O="$KERNEL_OUTPUT" M="$MODULE_BUILD" ARCH=arm64 LLVM=1 LLVM_IAS=1 -j"$(nproc)" modules
```

Actual local commands and results are in `devices/oneplus13/session_evidence/native-ltpo-20261104`: kernel-build.json/log, loader-tests.json (7 cases), install-tests.json (4 fixtures), prebuilt-abi.json, source.json, validation.json, and adfr-control-disassembly.txt. ShellCheck, bash -n and AST checks passed. This subtask did not write the real project or connect to a device.

The stock C17 setter parses `%u`, writes sa_min_fps and sets its changed flag; kobject/attr are not dereferenced, consistent with the reference NULL arguments. Some unsupported/display-state branches still return count: the module's successful_writes counter proves only the call returned success. Actual panel rate requires cold-boot verification of loader logs, loaded modules, min_fps parameter, stock ADFR state and panel TE after power/mode changes. No device success is claimed.

2026-11-04 runtime correction: the final policy metadata sync appends the broad system regex after the fixko regex. libselinux then resolves both KO files as system_file, which cannot be loaded by the dedicated loader. Both pack and runtime contexts now also include literal entries for fixko, load.sh and both KO files. The installer test appends the same broad regex and checks actual libselinux lookups in both metadata profiles. No system_file module_load permission is added.
