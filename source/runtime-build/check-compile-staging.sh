#!/bin/bash
set -euo pipefail
root_stage=/root/op13-rust-runtime-build/root
mount -t proc proc "$root_stage/proc"
mount -t tmpfs -o mode=755,size=1m tmpfs "$root_stage/dev"
mknod "$root_stage/dev/null" c 1 3
mknod "$root_stage/dev/zero" c 1 5
mknod "$root_stage/dev/random" c 1 8
mknod "$root_stage/dev/urandom" c 1 9
chmod 666 "$root_stage/dev/null" "$root_stage/dev/zero" "$root_stage/dev/random" "$root_stage/dev/urandom"
mount -t tmpfs -o mode=1777,size=128m tmpfs "$root_stage/tmp"
mount -t tmpfs -o mode=755,size=512m tmpfs "$root_stage/work"
chroot "$root_stage" /usr/bin/python3 -B - <<'PY'
import runpy
from pathlib import Path
Path('/work/diagnostics').mkdir(parents=True,exist_ok=True)
scope=runpy.run_path('/opt/op13/runtime_diagnose.py')
for name in ('python_extensions','java','host_compile','ndk_compile','selinux_library','xattrs_erofs','apktool','bionic'):
    scope['check'](name,scope[name])
PY
