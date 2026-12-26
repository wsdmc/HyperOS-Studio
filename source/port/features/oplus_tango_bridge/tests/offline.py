#!/usr/bin/env python3
"""Run ARM64 helper offline in a private WSL mount namespace; no ADB."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import select
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "out/fixture"
PROPS = FIXTURE / "properties"
VALUES = (
    ("ro.product.cpu.abilist64", 0), ("ro.product.cpu.abilist32", 0),
    ("ro.product.cpu.abilist", 0), ("ro.vendor.mi_fake_32bit_support", 1),
    ("ro.vendor.mi_support_zygote32_lazyload", 1), ("test.unrelated", 0),
    ("test.concurrent", 2),
)
CONTEXTS = ("u:object_r:build_prop:s0", "u:object_r:vendor_mi_32bit_prop:s0", "u:object_r:test_concurrent_prop:s0")


def property_info():
    data = bytearray(24)
    def add(blob):
        while len(data) % 4:
            data.append(0)
        off = len(data)
        data.extend(blob)
        return off
    def text(s):
        return add(s.encode() + b"\0")
    context_text = [text(s) for s in CONTEXTS]
    contexts = add(struct.pack("<" + "I" * (len(context_text)+1), len(context_text), *context_text))
    string = text("string")
    types = add(struct.pack("<2I", 1, string))
    empty = text("")
    root_entry = add(struct.pack("<4I", empty, 0, 0, 0))
    entries = []
    for key, context in VALUES:
        name = text(key)
        entries.append(add(struct.pack("<4I", name, len(key), context, 0)))
    exact = add(struct.pack("<" + "I" * len(entries), *entries))
    root = add(struct.pack("<7I", root_entry, 0, 0, 0, 0, len(entries), exact))
    struct.pack_into("<6I", data, 0, 1, 1, len(data), contexts, types, root)
    return bytes(data)


def setup():
    PROPS.mkdir(parents=True, exist_ok=True)
    if (PROPS / "property_info").exists():
        (PROPS / "property_info").chmod(0o600)
    (PROPS / "property_info").write_bytes(property_info())
    (PROPS / "property_info").chmod(0o444)
    for name in (*CONTEXTS, "properties_serial"):
        path = PROPS / name
        if path.exists():
            path.chmod(0o600)
        with path.open("wb") as out:
            out.write(struct.pack("<4I", 112, 0, 0x504f5250, 0xfc6ed0ab) + bytes(112))
            out.truncate(128 * 1024)
        path.chmod(0o444)
    # Real fixture directories stay below the exclusively owned task directory.
    (FIXTURE / "data").mkdir(exist_ok=True)
    (FIXTURE / "dev_socket").mkdir(exist_ok=True)
    (FIXTURE / "binfmt").mkdir(exist_ok=True)
    for child in (FIXTURE / "binfmt").iterdir():
        if child.is_file():
            child.unlink()
    (FIXTURE / "binfmt/register").touch()
    (FIXTURE / "binfmt/tango_translator").touch()
    (FIXTURE / "tango32").touch()


def command(executable, *args, ok=0):
    result = subprocess.run(["qemu-aarch64", *( ["-strace"] if os.environ.get("TANGO_TEST_STRACE") else []), str(ROOT / "out" / executable), *args], text=True, capture_output=True, timeout=8)
    if result.returncode != ok:
        raise RuntimeError(f"{executable} {' '.join(args)} returned {result.returncode}, expected {ok}\n{result.stdout}{result.stderr}")
    return {"command": [executable, *args], "code": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}


def mutate_area(case):
    path = PROPS / CONTEXTS[0]
    path.chmod(0o600)
    if case == "bad-magic":
        with path.open("r+b") as out:
            out.seek(8)
            out.write(struct.pack("<I", 0))
    elif case == "bad-version":
        with path.open("r+b") as out:
            out.seek(12)
            out.write(struct.pack("<I", 1))
    elif case == "bad-reserved":
        with path.open("r+b") as out:
            out.seek(16)
            out.write(struct.pack("<I", 1))
    elif case == "bad-size":
        with path.open("r+b") as out:
            out.truncate(64 * 1024)
    elif case == "bad-used":
        with path.open("r+b") as out:
            out.write(struct.pack("<I", 128 * 1024))
    path.chmod(0o666 if case == "world-write" else 0o444)
    if case == "bad-owner":
        os.chown(path, 1000, 0)
    if case == "symlink":
        real = path.with_name("target")
        path.rename(real)
        path.symlink_to(real.name)
    if case == "bad-info":
        info = PROPS / "property_info"
        info.chmod(0o600)
        data = bytearray(info.read_bytes())
        struct.pack_into("<I", data, 20, len(data) - 4)
        info.write_bytes(data)
        info.chmod(0o444)


def namespace_run():
    if os.geteuid() != 0:
        raise RuntimeError("offline mount namespace requires WSL root")
    setup()
    def mount(*args):
        subprocess.run(["mount", *args], check=True, capture_output=True, text=True)
    mount("--make-rprivate", "/")
    FIXTURE.mkdir(parents=True, exist_ok=True)
    mount("-t", "tmpfs", "-o", "mode=0755", "tmpfs", str(FIXTURE))
    setup()
    # WSL has no Android property tree. This bind is private to this process tree.
    Path("/dev/__properties__").mkdir(exist_ok=True)
    mount("--bind", str(PROPS), "/dev/__properties__")
    results = []
    results.append(command("tango-test-driver"))
    setup()
    command("tango-test-driver", "--seed")
    writer=subprocess.Popen(["qemu-aarch64", str(ROOT / "out/tango-test-driver"), "--concurrent-writer"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if not select.select([writer.stdout],[],[],5)[0] or writer.stdout.readline().strip()!="WRITER READY":
        writer.kill()
        raise RuntimeError("Concurrent writer did not start")
    result=command("tango-test-driver", "--properties-only")
    (PROPS / "test-stop").touch()
    stdout,stderr=writer.communicate(timeout=5)
    if writer.returncode!=0:
        raise RuntimeError("Concurrent writer failed: "+stdout+stderr)
    (PROPS / "test-stop").unlink()
    results.append({"case": "unrelated-context-concurrent-observation", **result, "observation": stdout.strip()})
    results.append(command("op13-tango-postfs", "arbitrary", ok=64))
    results.append(command("op13-tango-postfs", "--self-test", ok=64))
    # The production helper fails closed before any default filesystem work.
    for case in ("bad-magic", "bad-version", "bad-reserved", "bad-size", "bad-used", "world-write", "bad-owner", "symlink", "bad-info"):
        for child in PROPS.iterdir():
            if child.is_symlink():
                child.unlink()
            else:
                os.chown(child, 0, 0)
        setup()
        mutate_area(case)
        results.append({"case": case, **command("tango-test-driver", "--properties-only", ok=1)})
    for child in PROPS.iterdir():
        if child.is_symlink():
            child.unlink()
        else:
            os.chown(child, 0, 0)
    setup()
    results.append({"case": "all-five-absent-rejected", **command("tango-test-driver", "--properties-only", ok=1)})
    results.append(command("tango-test-driver", "--seed"))
    results.append({"case": "all-five-existing", **command("tango-test-driver", "--properties-only")})
    results.append({"case": "all-five-ready", **command("tango-test-driver", "--properties-only")})
    setup()
    command("tango-test-driver", "--seed-unsupported")
    prior={p.name:p.read_bytes() for p in PROPS.iterdir()}
    results.append({"case": "unsupported-old-value-rejected", **command("tango-test-driver", "--properties-only", ok=1)})
    if prior!={p.name:p.read_bytes() for p in PROPS.iterdir()}:
        raise RuntimeError("Unsupported old value caused partial mutation")
    setup()
    command("tango-test-driver", "--seed")
    command("tango-test-driver", "--properties-only")
    # A new binfmt_misc superblock in the private mount namespace has a separate
    # handler table on this Linux 6.6 host. No existing system handler is changed.
    Path("/data").mkdir(exist_ok=True)
    mount("--bind", str(FIXTURE / "data"), "/data")
    Path("/dev/tango32").touch(exist_ok=True)
    mount("--bind", str(FIXTURE / "tango32"), "/dev/tango32")
    (FIXTURE / "system_ext/bin").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "out/op13-tango-postfs", FIXTURE / "system_ext/bin/tango_translator")
    (FIXTURE / "system_ext/bin/tango_translator").chmod(0o755)
    Path("/system_ext").mkdir(exist_ok=True)
    mount("--bind", str(FIXTURE / "system_ext"), "/system_ext")
    mount("--bind", str(FIXTURE / "binfmt"), "/proc/sys/fs/binfmt_misc")
    mount("-t", "binfmt_misc", "binfmt_misc", "/proc/sys/fs/binfmt_misc")
    results.append({"case": "fixed-filesystem-and-register-handler", **command("tango-test-driver", "--filesystem-only")})
    registration = Path("/proc/sys/fs/binfmt_misc/tango_translator").read_text()
    if "flags: POCF" not in registration or "interpreter /system_ext/bin/tango_translator" not in registration:
        raise RuntimeError("Unexpected Tango binfmt handler: " + registration)
    results.append({"case": "fixed-filesystem-and-existing-handler", **command("tango-test-driver", "--filesystem-only")})
    if Path("/proc/sys/fs/binfmt_misc/tango_translator").read_text() != registration:
        raise RuntimeError("Existing handler changed")
    expected = {"tango": 0o755, "tango/log": 0o777, "tango/pretrans_log": 0o777}
    for rel, mode in expected.items():
        if ((FIXTURE / "data" / rel).stat().st_mode & 0o7777) != mode:
            raise RuntimeError("Unexpected directory mode: " + rel)
    if (FIXTURE / "tango32").stat().st_mode & 0o7777 != 0o666:
        raise RuntimeError("Unexpected Tango device mode")
    results.append({"case": "production-default", **command("op13-tango-postfs")})
    Path("/dev/socket").mkdir(exist_ok=True)
    mount("--bind", str(FIXTURE / "dev_socket"), "/dev/socket")
    server=socket.socket(socket.AF_UNIX)
    server.bind("/dev/socket/zygote_secondary")
    results.append({"case": "fallback-existing-socket", **command("op13-tango-postfs", "--fallback")})
    server.close()
    Path("/dev/socket/zygote_secondary").unlink()
    Path("/dev/socket/zygote_secondary").touch()
    results.append({"case": "fallback-nonsocket-rejected", **command("op13-tango-postfs", "--fallback", ok=1)})
    Path("/dev/socket/zygote_secondary").unlink()
    results.append({"case": "fallback-missing-socket-bounded", **command("op13-tango-postfs", "--fallback", ok=1)})
    output = ROOT / "out/offline-results.json"
    output.write_text(json.dumps({"scope": "QEMU ARM64 isolated mount namespace; no phone", "checks": results}, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"passed": len(results), "results": str(output)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace-child", action="store_true")
    args = parser.parse_args()
    if args.namespace_child:
        namespace_run()
    else:
        subprocess.run(["unshare", "--mount", "--fork", sys.executable, str(Path(__file__).resolve()), "--namespace-child"], check=True)


if __name__ == "__main__":
    main()
