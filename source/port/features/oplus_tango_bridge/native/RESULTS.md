# Offline validation — 2026-11-11

The final r25c/API33 helper is 634,232 bytes, static ARM64 EXEC, all LOAD
segments aligned to 0x4000, with no PT_INTERP/DT_NEEDED and a non-executable
stack. Windows r29/API35 also compiled to 493,200 bytes and passed the same
offline test suite before the r25c run. Explicit missing --ndk failed without
producing a replacement binary.

Final framework-toolchain commands:

```text
python3 native/build.py --ndk /root/oneplus13-hyperos4-work/tools/android-ndk-r25c --output out/op13-tango-postfs
python3 tests/build_tests.py --ndk /root/oneplus13-hyperos4-work/tools/android-ndk-r25c
python3 tests/offline.py
```

24 command/case records passed. The genuine Bionic Update sample confirmed
four updates, target serial advancing by two, global serial advancing once
per update, key/global futex wake, unchanged unrelated value, all mappings
restored read-only, and repeated execution making zero changes.

Additional cases covered arbitrary CLI and self-test rejection; invalid
magic/version/reserved words/capacity/bytes_used; unsafe write permissions,
owner or symlink; invalid property_info bounds; all properties missing;
existing and already-correct values; unknown old ABI rejection with every
property file byte unchanged; directory/device modes; actual binfmt
registration and existing-handler idempotence; full production default;
fallback with existing socket, nonsocket path, and absent service.

A separate process wrote an unrelated property in another context 16,703
times while the fixed helper updated its four changed keys. This sample
completed without abort, had final global serial 16,714, and observed no
decrease. This does not establish correctness for all writer schedules;
Bionic's single-writer contract remains a stated limitation.

Tests run qemu-aarch64 in a private WSL mount namespace. Property files are
synthetic fixtures on private tmpfs below this task directory. binfmt uses a
separate mounted superblock and a harmless test interpreter; no existing
handler is changed, and no ARM32 program is executed. No ADB or phone action,
ROM project mutation, IMG mount/readback, hashes or external backups occur.

The separate test driver exposes fixture-only options and Add solely to
seed empty fixtures. It is not distributed as the production executable;
the production helper performs only Update on its fixed five keys.

Archived results are in `../verification/native-offline-results.json`.
Running the included tests again writes `../out/offline-results.json`.
These are offline results only: real post-fs-data execution, enforcing
SELinux, cold boot, zygote and application installation are unverified here.
