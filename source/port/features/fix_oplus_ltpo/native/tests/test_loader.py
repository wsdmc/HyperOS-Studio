#!/usr/bin/env python3
"""Exercise the real loader's boot/order/error gates without touching Android."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

MODULE = Path(__file__).resolve().parents[1]
LOADER = MODULE / "prebuilt/system/system/fixko/load.sh"
MOCK = r'''
getprop() {
    boot_value=$(cat "$TEST_ROOT/boot")
    printf 'boot:%s\n' "$boot_value" >> "$TEST_ROOT/events"
    printf '%s\n' "$boot_value"
}
uname() { printf '%s\n' "$TEST_KERNEL"; }
sleep() {
    printf 'sleep:%s\n' "$1" >> "$TEST_ROOT/events"
    tick=$(cat "$TEST_ROOT/ticks")
    tick=$((tick + 1))
    printf '%s\n' "$tick" > "$TEST_ROOT/ticks"
    if [ "$1" = 1 ] && [ "$tick" -ge "$TEST_BOOT_AFTER" ]; then
        printf '1\n' > "$TEST_ROOT/boot"
    fi
    if [ "$1" = 0.1 ] && [ "$tick" -ge "$TEST_TP_AFTER" ]; then
        mkdir -p "$TEST_ROOT/tp_notify"
    fi
}
insmod() {
    [ "$(cat "$TEST_ROOT/boot")" = 1 ] || return 98
    printf 'insmod:%s\n' "$*" >> "$TEST_ROOT/events"
    case "$1" in
        */op13_fod_bridge.ko) [ "$TEST_FAIL" != fod ] ;;
        */op13_ltpo_restore.ko) [ "$TEST_FAIL" != ltpo ] ;;
        *) return 99 ;;
    esac
}
log() { printf 'log:%s\n' "$*" >> "$TEST_ROOT/events"; }
'''


def run_case(name, *, kernel="6.6.118-android15", boot=1, boot_after=0,
             tp=True, tp_after=0, loaded="", fail="", exit_code=0,
             expected=("fod", "ltpo"), expected_sleeps=0):
    with tempfile.TemporaryDirectory(prefix="op13-loader-test-") as tmp:
        root = Path(tmp)
        (root / "boot").write_text(str(boot))
        (root / "ticks").write_text("0")
        (root / "modules").write_text(loaded)
        if tp:
            (root / "tp_notify").mkdir()
        script = LOADER.read_text().replace("/proc/modules", str(root / "modules"))
        script = script.replace("/sys/module/oplus_bsp_tp_notify", str(root / "tp_notify"))
        script = script.replace("/system/fixko", str(root / "fixko"))
        env = dict(os.environ, TEST_ROOT=tmp, TEST_KERNEL=kernel,
                   TEST_BOOT_AFTER=str(boot_after), TEST_TP_AFTER=str(tp_after), TEST_FAIL=fail)
        result = subprocess.run(["/bin/sh", "-s"], input=MOCK + script,
                                text=True, capture_output=True, env=env, timeout=10)
        events = (root / "events").read_text().splitlines()
        loads = [e for e in events if e.startswith("insmod:")]
        names = ["fod" if "op13_fod_bridge.ko" in e else "ltpo" for e in loads]
        assert result.returncode == exit_code, (name, result.returncode, events, result.stderr)
        assert names == list(expected), (name, names)
        sleeps = [e for e in events if e.startswith("sleep:")]
        assert len(sleeps) == expected_sleeps, (name, sleeps)
        if loads:
            first = events.index(loads[0])
            assert "boot:1" in events[:first], (name, events)
            assert not any(e.startswith("sleep:") for e in events[first:]), (name, events)
        for load in loads:
            if "op13_ltpo_restore.ko" in load:
                assert load.endswith(" min_fps=60 delay_ms=350 apply_on_load=1"), load
        return {"name": name, "exit_code": result.returncode,
                "events": [e.replace(tmp, "$FIXTURE") for e in events]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    cases = [
        run_case("boot_and_tp_wait", boot=0, boot_after=2, tp=False, tp_after=5,
                 expected_sleeps=5),
        run_case("6.12_rejected", kernel="6.12.45", expected=()),
        run_case("6.6_minor_unrestricted", kernel="6.6.142-any-suffix"),
        run_case("already_loaded", loaded="op13_fod_bridge 1 0 - Live 0\nop13_ltpo_restore 1 0 - Live 0\n", expected=()),
        run_case("tp_timeout", tp=False, tp_after=999, expected=("ltpo",),
                 expected_sleeps=50, exit_code=1),
        run_case("fod_failure_preserves_reference_ltpo_attempt", fail="fod", exit_code=1),
        run_case("ltpo_failure", fail="ltpo", exit_code=1),
    ]
    result = {"cases": cases, "passed": len(cases), "device_test": False}
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"passed": len(cases), "record": str(args.record)}))


if __name__ == "__main__":
    main()
