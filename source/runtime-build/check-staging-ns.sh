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
python3 -u /mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui/runtime-build/check_staging.py
