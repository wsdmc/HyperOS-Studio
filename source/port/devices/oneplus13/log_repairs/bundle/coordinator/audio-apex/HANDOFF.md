# Current-input Bluetooth APEX log repair

Status: automatic module complete; existing key matched; actual independent
first-apply and already-patched rerun passed.

Owner: `/root/native_patch_review`. Writes are restricted to `coordinator/audio-apex`
and `/root/op13-log-repairs-20261108/coordinator/audio-apex`. Production and
`audio-logs` remain read-only.

The actual current input is
`/root/oneplus13-hyperos4-work/project/system/system/apex/com.android.bt.apex`.
On 2026-11-08 the existing key
`port/features/fix_oplus_lhdc/keys/com.android.bt.avb.pem` was exported using the
existing `avbtool extract_public_key`; the 1,032 public bytes equal the current
ZIP `apex_pubkey` exactly. No private bytes or identification hash was printed.
Actual initial check:
`/root/op13-log-repairs-20261108/coordinator/audio-apex/key.0wu5s8ep/key-check.json`,
exit 0. This removes the assumed missing-key blocker for this exact current input.

The build invokes `coordinator/audio-jni/module/patch_jni_logs.py:patch(data)` on a
fresh JNI extraction from the current APEX. It reuses only the existing
`repack_bt_apex.py` filesystem/AVB/outer ZIP helpers; it does not invoke LHDC
preparation, functionality patches, DEX changes, library injection or old JNI.
The original `apex_pubkey`, outer Signing Block and META-INF remain unchanged.

Path checks reject symlinks in parents or leaves, hardlinked input files and
existing outputs. Every run and candidate is new under the supplied Linux work
directory; source/key inode identity is rechecked before publishing. The payload JNI inode
must be a regular single-link file with the expected existing metadata before
replacement. These are isolated APEX build payloads, not partition IMG work.

## Actual result

- Linux candidate:
  `/root/op13-log-repairs-20261108/coordinator/audio-apex/build.tids99pz/candidate/system/system/apex/com.android.bt.apex`
  — 135,785,528 bytes.
- Windows artifact:
  `coordinator/audio-apex/artifacts/system/system/apex/com.android.bt.apex`.
- Input was 136,019,000 bytes, JNI freshly extracted from it was 16,266,672 bytes.
  The validated JNI transform changed four instruction sites / 14 bytes. All
  changes were within the current plan, length remained unchanged, and a second
  in-memory `patch()` returned the exact same bytes with four already-patched
  states. The audio-jni owner's 11 mutation tests were reused, not rerun.
- `build.tids99pz/build-result.json` records 22 actual filesystem/AVB/ZIP command
  executions; all returned 0. Initial key check and the build's repeated key
  check both returned 0 with direct public-byte equality.
- Existing payload inode was regular, single-link, uid/gid 1000:1000, mode 0644,
  SELinux `u:object_r:system_lib_file:s0`. Its replacement retains those fields;
  the ordinary rebuild assigns fresh inode timestamps. The 16 MiB transient
  growth followed existing storage helpers, then `resize2fs -M` shrank the
  staging filesystem before signing.
- Existing `sign_payload()` signed the modified payload using the matching
  original project key. The current `apex_pubkey` is unchanged, including its
  1,032 bytes. No trust-store or key substitution occurred.
- The existing `repack_zip()` preserved all ten non-payload member contents and
  member order, including `apex_pubkey`, manifests, CERT.SF/CERT.RSA/MANIFEST.MF,
  resources and `compat.json`. It reinserted the exact original 4,096-byte APK
  Signing Block and checked the payload is stored and 4,096-byte aligned.
- Eight path-isolation tests passed: existing output, outside root, leaf and
  parent symlinks, dangling symlink, hardlinked input/output, and new candidate
  inode with existing bytes unchanged. Source/key inode metadata stayed unchanged
  throughout the actual build. Python AST and whitespace checks passed.

## Automatic module and current-input lifecycle

Entry: `coordinator/audio-apex/module/apply.sh`, sourced by the existing runner
after loading `tools/tools.sh`. It calls `init_port_env`, uses the current
`project_dir` and `port_dir`, resolves zipalign through
`toolchain_resolve_zipalign`, and installs only a freshly built candidate with
`replace_file_if_different`. It does not source another tools environment.

- Required record variable: `OP13_AUDIO_APEX_RECORD_DIR`.
- Optional Linux staging variable: `OP13_AUDIO_APEX_WORK_DIR`, defaulting to
  `$OP13_AUDIO_APEX_RECORD_DIR/work`. Record/work directories must be separate
  from the current project and framework. The current storage helper embeds
  staging paths into debugfs requests, so work paths with whitespace, quotes or
  backslashes are rejected before any project write.
- Include this whole `audio-apex` directory and its sibling
  `audio-jni/module/patch_jni_logs.py` in the bundle. The module locates its
  dependency relatively; no absolute research path or prebuilt JNI is used.
- The current framework provides the existing
  `features/fix_oplus_lhdc/repack_bt_apex.py` storage helper, existing AVB key and
  avbtool. This module never invokes the LHDC feature entry or functionality
  transforms. A changed/mismatched key fails without changing trust.
- Order it after any other selected current Bluetooth APEX transforms. The
  module consumes the final current `system/system/apex/com.android.bt.apex`.
  No source candidate or old decoded JNI is an input to the module.
- External path, mode, owner and xattrs are retained. This is an existing-file
  content update, so current contexts/fsconfig entries are unchanged according
  to the tools metadata contract.
- Missing APEX warns and skips locally. Existing unsupported archives, unknown
  or ambiguous JNI structures, symlinks/hardlinks and changed current inputs
  fail with a nonzero result before installation. The existing JNI rules
  recompute all four instruction addresses from the current ELF; older
  addresses occur only in evidence.

`module/lifecycle.py` creates one `apex.*/apply-result.json` per invocation.
Successful first application records `state=applied`; exact semantic repeats
record `state=already_patched` and `project_written=false`. Just before calling
the existing replacement helper, it rechecks current target/key/candidate
identities (dev/inode/nlink/size/mtime/ctime/mode/uid/gid) and target attributes.
An intervening newer input is rejected rather than overwritten by an old run.

The already-patched path extracts the JNI from that invocation's current APEX,
confirms all four exact patched instruction states, then stops. It neither
rebuilds/signs a payload, runs zipalign, creates an APEX candidate, cleans a
patched state nor calls the installation helper. It retains only its fresh
check/run evidence in the supplied scratch tree.

On 2026-11-08, `test_lifecycle.py` ran under `coordinator/run_heavy.sh` using an
independent `shutil.copy2` of the then-current production input. Fixture and
source were regular files with distinct inodes and one link each. No symlink
or hardlink was used to substitute for the independent carrier.

- First real sourced-module invocation: exit 0, state `applied`, 22 storage
  commands all exit 0, four JNI instruction sites / 14 bytes changed. Fixture
  mode 0640, uid/gid and a deliberate `user.audio_apex_test` xattr were retained.
- Second invocation: exit 0, state `already_patched`; complete target bytes,
  inode, mtime, ctime, mode, uid/gid and xattrs were unchanged. The build record
  contains only two read-only debugfs requests (stat and dump), plus its separate
  matching public-key check. No candidate directory or rebuild was created.
- A target permission change after the semantic check caused the shared
  pre-install guard to reject the stale run, preserving the newer target.
- Missing target: exit 0 / warning, even with no record variable. Unsupported
  existing APEX, symlink and hardlink targets: exit 1, inputs unchanged.
- Seven checks / seven actual CLI invocations passed. The original eight path
  tests and previous standalone build were reused, not repeated.

Actual lifecycle work:
`/root/op13-log-repairs-20261108/coordinator/audio-apex/lifecycle.j53jvsgm`.
Portable lifecycle evidence is `evidence/lifecycle-tests.json`; detailed
first/second apply, build, key checks and CLI logs are in
`evidence/lifecycle/`. The fixture was subsequently set to 0600 deliberately
for the stale-input rejection test; it is not the exported candidate artifact.

Run the module through the parent bundle manifest once registered. The existing
heavy queue belongs outside the runner/module (do not nest the shared lock).
The parent coordinator owns manifest registration and shared runner changes.

## Standalone build reproduction

Run the supplied driver under the existing shared heavy-work queue:

```sh
bash /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/coordinator/run_heavy.sh \
  python3 -B /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/coordinator/audio-apex/build_current.py \
  --port /root/oneplus13-hyperos4-work/port \
  --input /root/oneplus13-hyperos4-work/project/system/system/apex/com.android.bt.apex \
  --work /root/op13-log-repairs-20261108/coordinator/audio-apex \
  --zipalign /root/oneplus13-hyperos4-work/port/host_tools/sdk-build-tools/zipalign \
  --jni-patch /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/coordinator/audio-jni/module/patch_jni_logs.py
```

The standalone driver creates a new run and repeats the key check against the
current ZIP. Only an unpatched recognized JNI creates a candidate; an exact
already-patched state returns without rebuilding. A mismatched key, unknown JNI
or aliasing path fails instead of changing trust or copying an old library. The
standalone driver does not install anything; the automatic module installs to
the selected isolated project through the existing tools helper.
Integration should build from the final current Bluetooth APEX after preceding
independent transforms; the actual target partition is `system` and tree path is
`system/system/apex/com.android.bt.apex`. External target mode/uid/gid are preserved,
so no external metadata path change is introduced.

Original candidate evidence:
`evidence/key-check.json`, `evidence/build-result.json`,
`evidence/build-key-check.json`, `evidence/path-tests.json`, and
`evidence/static-checks.json`. Exact command arguments and outputs are recorded;
private key contents are neither printed nor copied into this delivery.

## Limits

No production file, device, partition IMG or shared audio owner source was
modified. The repeat-module test consumed its first result as the next current
input, extracting that input's JNI for its required semantic check; there was
no separate output payload readback or mount solely for inspection. Existing
storage helper ZIP/CRC/alignment/Signing Block checks ran as part of packaging;
no separate output filesystem readback or `avbtool verify_image` was run.
`sign_payload()` necessarily computes the original workflow's AVB hashtree and
signature; no MD5/SHA identification or source/image hash comparison was added.

The old outer Signing Block and META-INF are preserved signing material; their
content signatures were not regenerated, so preservation is not a claim that
outer content-integrity validation succeeds after modifying the payload. Payload
signing completed with the matching existing key, but apexd activation, ART/native
loading, Bluetooth playback/reconnection and logd CPU improvement remain untested
on-device. The APEX candidate must not be described as runtime-verified. Current
fixture success and the JNI owner's relocation/control-flow mutation tests do
not guarantee every future ROM version: unsupported key, layout or semantics
requires an explicit rule update.
