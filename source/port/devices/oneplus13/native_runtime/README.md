# OnePlus 13 original Millet and fixed 30℃ board modules

`devices/oneplus13/native_runtime/apply.sh` adds the selected original modules to the inner `system/system/op13-compat` directory and preserves their original postboot loaders, init RC and complete CIL. The board module reports both compatibility values as 30000; this is a fixed compatibility value, not a measurement of physical board temperature.

The module is part of `entry.py` group `native-runtime`, after carrier writers and before `log-repairs` and policy stages. It has a separate lifecycle from APK/native-library semantic repairs: it adds selected kernel modules and their postboot services without modifying existing carriers. The final entry merges generated `native-policy.cil` with other native fragments, supplies it to the early native policy pass, then uses the existing upstream bundle registry and original Maga/Xiaomi secilc workflow. The original Millet `typepermissive millet`, proc genfscon and board sysfs genfscon remain present. This does not claim neverallow validation beyond the existing merger's actual flags.

Run the module from the port entry:

```bash
python3 -B devices/oneplus13/entry.py apply --project /path/to/isolated-project \
  --record /path/to/run-record --phase native-runtime
```

The build adds the two selected payloads without inspecting the ColorOS kernel release or stock module version metadata. The bundled payload files, existing targets and partition metadata are still validated. Module loading on a new ROM is verified on the device.

Millet additionally requires current `ro.millet.netlink=31` in the project's current product/inner-system properties. Missing property skips Millet and permits the independent board addition; duplicate, malformed or unknown values fail. Missing packaged KO, loader or mandatory config fails before any write. Existing targets must be byte-identical ordinary unlinked files. Source/target/metadata/record symlinks, hardlinked carriers, conflicting reserved metadata, wrong parent types, reused output records and record overlap with project/port reject.

`OP13_NATIVE_RUNTIME_RECORD` names a fresh, empty external output directory. Entry supplies one per run; standalone module execution defaults to an external mktemp directory. Outputs include `preflight.json`, `payload.tsv`, `selected.txt`, metadata patches and selected full `native-policy.cil`. Both `DNA_config` and `config` metadata profiles and their priority come exclusively from `tools.sh`. File modes are 0644, compat-directory fsconfig is 0755, and existing metadata modes are preserved.

Provenance: selected Millet `thermal-power/millet/artifacts-original-zip/millet_core.ko` (454152 bytes) and selected fixed board `thermal-power/thermal-node/artifacts/op13_board_temp.ko` (281368 bytes), under the 2026-11-08 repair materials. Original loaders/configs are preserved; original research apply/preflight are retained as inert provenance text. The board source, Makefile and ABI/KCFI inspectors are included for review, not invoked to replace the selected binary. Neither self-built Millet nor the 36℃ variant is substituted.

Validation: `python3 -B devices/oneplus13/native_runtime/test_native_runtime.py` runs 14 local fixtures through the real port entry, tools metadata helpers and bundle requirement checks. Tests cover profiles, idempotence, original payload/loaders, full policy/genfscon, OTA input independence and Millet protocol decisions, metadata/file conflicts, links, record boundaries, required source closure, board KCFI mutation and early policy ordering. These are local fixture validations; this integration did not execute the production ROM, access a device, rebuild images or retest a new ROM boot. Reverting requires removing only the six module files and their owned metadata/policy entries through the existing framework; no automatic backups are created.
