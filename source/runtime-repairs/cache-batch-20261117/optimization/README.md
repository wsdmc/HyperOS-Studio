# Boot cache metadata batching integration, 2026-11-17

This optimization removes repeated metadata scans and rewrites in the existing
Windows/Linux ROM boot-cache cleanup. After independent testing, it was explicitly
authorized and installed into /opt/hyperos-studio/runtime and
/root/op13-hyperos-studio-linux/runtime only. Both installed copies passed all 15
test groups and five full synthetic smoke checks; see integrated-result.json.
Shared Windows/offline source PORT and delivered images remain unchanged.

Observed full-build publication had 1,694 cache artifacts and 1,699 removals. The
existing shell calls remove_path_if_exists and remove_part_metadata_prefix for
each row. The latter starts Python for contexts and fsconfig, rescans each whole
file, deduplicates first keys and rewrites metadata repeatedly. The preflight also
loops through the same prefixes repeatedly in memory.

The candidate patch changes three files under devices/oneplus13/log_repairs:

- boot_cache.py: use an indexed literal prefix filter during the existing full
  preflight. Original classpath discovery, family/ISA selection, symlink checks,
  metadata path resolution and retained-contexts validation remain in effect.
- boot_cache.sh: keep the entire preflight and each original
  remove_path_if_exists call, then commit metadata once after every deletion
  succeeds. No unvalidated direct cache unlink replaces the original API.
- cache_batch_metadata.py: reuse the original metadata_key, prefix validation,
  normalization and write_lines functions. Filter each selected contexts/fsconfig
  file in one traversal, preserving comments, original duplicate semantics,
  escaped contexts keys and slash/parenthesis/bracket prefix boundaries.

The helper verifies the plan identity and current metadata resolution, framework
and carrier whitelist, unique removal rows and count, project containment, regular
independent metadata, absence of every deleted path, and unchanged metadata
identities before replacing any metadata. Each distinct cache parent is checked
once under the held original lock; every planned leaf is still checked for absence.
This avoids repeated ancestor lookups on mounted Windows filesystems without
following leaf symlinks. It writes using the original same-parent
temporary-file and os.replace path, retaining the original mode/owner policy and
no-change inode behavior. It creates no backup. The existing enclosing repair lock
remains the concurrency contract; this patch does not reopen or replace that lock.

The metadata commit moves after the complete path-deletion pass. A deletion
failure therefore leaves any already removed cache's metadata until a resumed
cleanup completes, instead of partially filtering metadata after each cache.
Publication still fails and does not report completion. This is a deliberate
ordering difference on failure; successful final metadata is byte-equivalent to
the original API sequence. As with the old API, replacing several metadata files
is not a filesystem-wide atomic transaction and does not preserve their mtimes,
ACLs or xattrs beyond what the original write_lines function preserves.

Before installation, these sources were compared directly as text, without hashes:

- Linux isolated baseline:
  /opt/hyperos-studio/runtime/root/root/oneplus13-hyperos4-work/port
- Windows offline runtime source:
  /root/op13-rust-runtime-build/root/root/oneplus13-hyperos4-work/port

boot_cache.py, boot_cache.sh and tools/partition_metadata.py matched exactly between
these baselines. The same generated patch was therefore valid for either original
baseline. Both Linux copies now contain the installed candidate; the Windows
offline source remains original. Windows desktop execution remains untested for
this change; the offline source path was used in the full synthetic
preflight/deletion test.

The second Linux runtime's preexisting tools/partition_metadata.py hardlink was
replaced atomically with the exact original bytes after explicit authorization.
Its link count changed from two to one so the original boot_cache.regular check
could pass; UID/GID/mode were preserved. No shared hardlink inode was modified and
no backup was created. See independent-tool-result.json.

Final installed validation is recorded in integrated-result.json and its four
installed test/smoke reports. The earlier candidate-only validation remains in
tests-result.json and integration-result.json. The tests include 160 deterministic
randomized oracle comparisons, contexts regex
boundaries/backslashes, duplicate keys, CRLF and exact final bytes, mode/owner,
idempotence, empty plans, traversal/unknown filename/partition/ISA rejection,
outside and dangling links, hardlinks, stale metadata, malformed retained contexts,
original/patched full create_plan equality and unchanged original shell deletion.
All fixtures are generated under this directory and removed when the tests finish.
No ROM, IMG or APK input is copied/read, and no digest is calculated.

benchmark-result.json records the measured 1,699-row benchmark and environment.
The generated fixture contains 3,000 retained rows per file, with 357,663 bytes of
contexts and 347,844 bytes of fsconfig. On WSL Python 3.14.4 with fixtures under
/mnt/e, original in-memory preflight took 4.517706 seconds and the indexed filter
plus normalization took 0.037703 seconds (119.82 times faster). Original repeated
metadata read/filter/write took 202.560965 seconds; the final batch including plan
and deleted-path validation took 9.640775 seconds (21.01 times faster). Final bytes
match exactly. The original baseline was reused only with the same generated
fixture byte counts and removal list after the candidate's parent validation was
optimized. The first candidate took 172.212125 seconds due to repeated ancestor
lookups; that intermediate result remains recorded rather than being hidden.
The original repeated metadata timing excludes Python startup and shell overhead;
it is a favorable lower bound for the old path. This synthetic result measures
metadata cleanup rather than whole-ROM pipeline speed. The initially measured
103.302794-second generated path-deletion timing used a stricter Python fixture
validator, is diagnostic only, and is not a measurement of the original shell API
or an advertised optimization. The current benchmark focuses on metadata; the
original shell API is exercised in smoke_integration.py.

The following are reproduction references against the unchanged original source.
They were not rerun during closeout. Do not generate the patch from an already
patched Linux installation:

```sh
python3 -I -B make_patch.py --port /root/op13-rust-runtime-build/root/root/oneplus13-hyperos4-work/port --compare-port /mnt/e/MIO/out/OnePlus13-HyperOS4-Rust-Desktop/source/port
python3 -I -B test_cache_batch.py --metadata /root/op13-rust-runtime-build/root/root/oneplus13-hyperos4-work/port/tools/partition_metadata.py
python3 -I -B smoke_integration.py --port /root/op13-rust-runtime-build/root/root/oneplus13-hyperos4-work/port
python3 -I -B benchmark_cache_batch.py --metadata /root/op13-rust-runtime-build/root/root/oneplus13-hyperos4-work/port/tools/partition_metadata.py --count 1699 --retained 3000
```

Reversing cache-batch-candidate.patch restores the old cleanup sequence; no image
or extra source backup is needed. Windows integration remains unexecuted; the
minimal exact staging/SquashFS/EXE method is in windows-packaging-review.md. The
user requested pause and shutdown after current closeout, so no new Windows build
or task is started here. All synthetic fixtures are cleaned, and root owns final
delivery synchronization, host cleanup and shutdown.
