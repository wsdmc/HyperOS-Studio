#!/bin/bash
set -u
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LANG=C.UTF-8 LC_ALL=C.UTF-8
export PYTHONDONTWRITEBYTECODE=1
export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64
export ANDROID_NDK_HOME=/root/oneplus13-hyperos4-work/tools/android-ndk-r25c
mount -t proc proc /proc 2>/dev/null || true
mount -t sysfs sysfs /sys 2>/dev/null || true
mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
mkdir -p /dev/pts
mount -t devpts devpts /dev/pts -o gid=0,mode=620 2>/dev/null || true
ln -s /proc/self/fd /dev/fd 2>/dev/null || true
ln -s /proc/self/fd/0 /dev/stdin 2>/dev/null || true
ln -s /proc/self/fd/1 /dev/stdout 2>/dev/null || true
ln -s /proc/self/fd/2 /dev/stderr 2>/dev/null || true
mount -t tmpfs -o mode=755,size=32m tmpfs /run
mount -t tmpfs -o mode=1777,size=256m tmpfs /tmp
mount -t tmpfs -o mode=1777,size=32m tmpfs /var/tmp
ip link set lo up
ip link set eth0 up 2>/dev/null || true
ip addr add 10.0.2.15/24 dev eth0 2>/dev/null || true
ip route add default via 10.0.2.2 2>/dev/null || true
for n in {1..10}; do [ -b /dev/vdb ] && break; sleep 1; done
if ! blkid -s TYPE -o value /dev/vdb | grep -q '^ext4$'; then
    mkfs.ext4 -F -m0 -O '^metadata_csum_seed' /dev/vdb
fi
mount -t ext4 -o discard,noatime /dev/vdb /work
mkdir -p /work/tmp /work/home /work/diagnostics
export HOME=/work/home TMPDIR=/work/tmp TMP=/work/tmp TEMP=/work/tmp
echo 'OP13_RUNTIME_TEST: starting'
python3 -B /opt/op13/runtime_diagnose.py
result=$?
echo "OP13_RUNTIME_TEST: exit $result"
sync
fstrim /work 2>/dev/null || true
poweroff -f
exec sleep 3600
