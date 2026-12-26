#!/usr/bin/env bash
# PID 1 after switch_root into the read-only minimal runtime.
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1

mountpoint -q /proc || mount -t proc proc /proc
mountpoint -q /sys || mount -t sysfs sysfs /sys
mountpoint -q /dev || mount -t devtmpfs devtmpfs /dev
mkdir -p /dev/pts
mountpoint -q /dev/pts || mount -t devpts devpts /dev/pts
ln -sfn /proc/self/fd /dev/fd
ln -sfn /proc/self/fd/0 /dev/stdin
ln -sfn /proc/self/fd/1 /dev/stdout
ln -sfn /proc/self/fd/2 /dev/stderr

mountpoint -q /run || mount -t tmpfs -o size=64m,nosuid,nodev tmpfs /run
mountpoint -q /tmp || mount -t tmpfs -o size=64m,nosuid,nodev tmpfs /tmp
if ! ip link set dev lo up || ! ip link set dev eth0 up \
    || ! ip -4 addr replace 10.0.2.15/24 dev eth0 \
    || ! ip -4 route replace default via 10.0.2.2 dev eth0; then
    printf 'Private QEMU host network could not be initialized.\n' >&2
    poweroff -f
    exit 1
fi
if [[ ! -b /dev/vdb ]]; then
    printf 'Dedicated private work disk /dev/vdb is missing.\n' >&2
    poweroff -f
    exit 1
fi
if ! blkid /dev/vdb >/dev/null 2>&1; then
    mkfs.ext4 -F -m 0 -L OP13WORK /dev/vdb || { poweroff -f; exit 1; }
fi
mount -o noatime,discard /dev/vdb /work || { poweroff -f; exit 1; }
# guest.initialize owns the empty-disk check and creates all job directories.

python3 -u -B /opt/op13/guest.py
op13_worker_exit=$?
printf 'OP13_GUEST_EXIT=%s\n' "$op13_worker_exit"
sync
fstrim /work >/dev/null 2>&1 || true
umount /work || true
poweroff -f
exit "$op13_worker_exit"
