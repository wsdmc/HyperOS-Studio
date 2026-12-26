# SLA logging correction independent review

Decision: the original code review blockers are closed offline for current
Ubuntu run `run.fgiev3u3` and `artifacts-logging-corrected`. No further source
correction is required by this review. Registry/release remains owned by the
root coordinator; this review does not mark Android runtime or benefit measured.

The earlier REVIEW.md and rejected candidate evidence remain historical. This
incremental pass uses the fresh current-input candidate's reopened Smali, its
first-record patch, and the actual exported corrected JAR. It does not use the
old fixture or old Mimd+SLA/EMPTY artifact and does not repeat a carrier build.

## Closed findings

- **Stack equality and VM mismatch:** the field is a StackTraceElement array;
  getStackTrace is followed by clone, check-cast and Arrays.equals(Object[],
  Object[]). The two original line/class-method textual collision pairs both
  reproduce with actual OpenJDK 21 (exit 0), and the corrected helper emits
  complete Throwable logs for both events in either pair. The independent
  interpreter uses separate immutable Frame objects and element equality,
  without the owner's behavior VM. Snapshot mutation and changed caller checks
  pass. No toString key remains in the corrected helper.
- **Monitor correctness:** flags in the actual exported DEX are `0x2`, and
  each helper has one monitor-enter and two monitor-exit instructions on the
  same receiver register. LOGGER's offsets are 0, 304, 307; RESET's are 0, 4,
  7. Independent CFG traversal of reopened code checks 168 LOGGER states and
  8 RESET states, with normal return and rethrow both at depth zero. Each
  potentially throwing instruction under the lock has catchall coverage.
  Six injected classification/full-log/reduced-log ordinary Exception or Error
  cases release the lock and preserve the intended fallback or propagation.
  A 16-call Python-thread interpreter probe has one full and 15 reduced events;
  it verifies emitted monitor flow in that interpreter, not Android scheduling.
- **Unknown wrappers:** complete straight-line wrapper argument/result/return
  checking rejects the original swapped-argument, unknown-call and forced-null
  variants, plus wrong return and added branch. In all five cases the target,
  accumulated changed.entries and record directory remain untouched. Current
  metadata annotations are retained; unsupported executable flows fail.
- **Expected Java-origin frames:** changing any frame 1-4 to native emits full
  Throwable twice. Frame zero remains required native. Caller stack equality
  covers class, method, file and line through actual StackTraceElement.equals.
- **Tag reaching definition:** the known tag is propagated over branches and
  conservative exception edges. Reassignment and bypassing the definition are
  both rejected. The unchanged original caught Throwable and message registers
  are passed to the logger.

## Preserved behavior

Every original acquisition and catch/return/registration instruction is retained.
The independent pass reverses the current first-record unified diff in memory,
then compares the original ensure graph with the reopened ensure after removing
only helper/reset insertions. They match. This supplements the owner's current
21-test and 39,102-method build evidence without rerunning that full suite.

First event, exact 30,000 ms boundary and greater-than-5,000 ms gap produce full
logs; bounded repeats remain E-level single lines. Changes in message, cause,
suppressed Throwable or runtime exception class produce the original full object.
The retired EMPTY guard is still rejected. Lookup and availability state are
not cached by this logging patch.

There are three direct ensure callers in the current SLA package: callSlaHalVoid,
SlaHalClient$3.onRegistration, and SLAService.updateSLAD. They have existing
monitors before the call; the latter uses the service's mSlaLock. The new helper
only acquires the client object and calls platform Throwable/frame/clock/Slog
operations. It never calls acquisitions, registration, callbacks or mLock code,
so this patch introduces no helper-to-mLock edge. Exact NoSuchElementException
classification avoids an arbitrary exception subclass executing code under the
lock. Other kinds reach full Slog.e; the original log already executes in caller
lock contexts. Future changes to surrounding locking require renewed review.

## Remaining boundaries

Android ART verifier/runtime has not executed this candidate. Native Binder
timing, IPC/lazy-service behavior, actual SLA availability and function remain
unverified. The patch still performs every query and constructs every exception;
native log lines remain. Array allocation and equality cost, new monitor
contention, real log reduction and matched logd/CPU change require root-owned
device measurement. Fresh build/reopen and independent offline review justify
moving beyond the code-review blocker, not claiming measured functional repair.

Wrapper compatibility is deliberately bounded to the understood generated
straight-line overloads. Future unknown wrapper or tag/ensure structures reject
instead of being guessed. The current parser's catch-range normalization matches
the rebuilt split outer catchall; the actual DEX and reopened helper graph agree.
This is not a guarantee for all future APK/JAR revisions.

## Evidence

- `correction-results.json`, `review_correction.py`: independent fresh-reopen
  behavior, negatives, monitor CFG and original diff reversal. Ubuntu Python3,
  final exit 0; no owner VM or heavy build.
- `corrected-helper-dex-independent.json`, `inspect_corrected_dex.py`: actual
  exported corrected JAR flags and monitor opcode offsets. Final exit 0.
- `java-collision-probe.json`: actual Java 21 collision demonstration; exit 0.
- Owner evidence consumed read only: `sla/evidence/logging-correction/` build,
  fresh reopen, helper DEX and method checks. Current-input source is coordinator
  `current-inputs-ubuntu-20261108/system_ext/framework/miui-services.jar`;
  original.archive/candidate isolation is recorded by the owner's build driver.

All writes are in this review directory or temporary children. No owner module,
shared registry, production, original ROM, phone, image or signing material was
written by this reviewer.
