# Current Ubuntu Mimd V2 plus corrected SLA composition

Verdict: PASS offline. `mimd-sla-results-final.json` is authoritative. Candidate
is `artifacts-mimd-sla/system_ext/framework/miui-services.jar`, 20902423 bytes.
Actual Linux run is
`/root/op13-log-repairs-20261108/coordinator/integration-ubuntu/mimd-sla.cezz6wol`.
Root notified this agent of final independent Mimd V2 PASS_OFFLINE before this
composition started; the corrected SLA review is
`../evidence/sla-logging-review/CORRECTION_REVIEW.md`. The retired EMPTY, previous
Mimd V1 and old Mimd+SLA candidates were not consumed.

Input is the real current DSU pull
`../current-inputs-ubuntu-20261108/system_ext/framework/miui-services.jar`,
20900543 bytes, described by its current manifest. `copy2` creates an independent
single-link candidate. `original.archive` is another real independent copy;
source, candidate and original are different inodes. No old DEX/whole JAR or
decoded cache was copied over the current input.

Actual command was `bash ../run_heavy.sh python3 -B compose_mimd_sla.py` under
Ubuntu-26.04 root, with full paths supplied. Five operations all exited 0:
current open, Mimd source patch in the unfinished session, corrected SLA plus
the sole actual finalize, fresh Mimd reopen, and fresh SLA in that same fresh
session. Mimd first cumulative entry is classes.dex; SLA preserves that entry
and adds classes2.dex. Both fresh reports are already_applied with empty
cumulative_changed_entries, and the fresh session has no finalized marker.
Fresh candidate bytes, mode/uid/gid/xattrs and full dev/inode/nlink/length/
mtime/ctime identities remained equal in the build driver. No second build or
decode was performed while correcting the subsequent comparison.

Only classes.dex and classes2.dex member contents differ from the current source.
All other 7 ZIP members, all 3 original META-INF members, member order and
non-target compression remain equal. The existing apk_patcher.sh JAR
open/finalize workflow used the original archive and META-INF. No new signature
or test certificate was introduced. This JAR's original signature material is
META-INF; the APK Signing Block checks belong to the separate five-module
composition, not a fabricated JAR block check.

All 89657 methods in 12102 classes across the two rebuilt DEX entries compare
equal between patched source Smali and the fresh reassembled Smali, with
instruction/exception flows and annotations retained. Thus unrelated current
methods and existing changes in those DEX files survive reassembly. The target
Mimd class has 45 equal method graphs; SLA's restored ensure acquisition,
catch and return graph matches the current independently reviewed SLA run.
The current reviewed SLA run's source original.archive remains the same source
input; only its reopened source evidence was consumed read-only for this check.

The initial text normalizer counted continuous labels at the same code address
as different ordered lines. Apktool legitimately merges those labels, making
the textual assertion fail after all five commands and fresh idempotence passed.
`mimd-sla-results.json` retains that failed assertion. Mimd already exposes a
canonical graph mapping labels to instruction target indexes. Reusing it for
this one target class, plus a separate unchanged annotation comparison, makes
the representation equivalent. Other methods continue using the existing SLA
normalizer, and SLA helper catches use its understood canonical signature.
`complete_mimd_sla.py` consumes the already-built/reopened run, performs these
checks and writes an independent export only; it never builds or opens a carrier.

The current source is still byte-equal to the real original.archive, and the
candidate is byte-equal to the fresh original.archive. Source/candidate full
bytes, attributes and identities remained unchanged through final check/export.
`evidence-mimd-sla/export.json` lists 14 compact records / 41250 bytes, with no
archive, decoded tree or signing keys. `source-checks-final.json` covers all five
new Python AST/whitespace/cache checks and embedded bash/ShellCheck exit 0.
No `.git` exists in source export/restored port, so no git-diff success is claimed.

This is actual offline same-session composition, not a real ROM or device test.
Android ART/verifier/signing acceptance, boot behavior, Mimd cgroup/Millet/freeze
function, native SLA acquisition/IPC behavior and matching log/CPU/energy changes
remain pending. No owner/shared source, registry, production, original ROM,
phone, image, checksum or extra backup was written by this agent.
