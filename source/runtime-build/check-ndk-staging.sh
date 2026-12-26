#!/bin/bash
set -euo pipefail
root_stage=/root/op13-rust-runtime-build/root
mount -t proc proc "$root_stage/proc"
mount -t tmpfs -o mode=755,size=1m tmpfs "$root_stage/dev"
mknod "$root_stage/dev/null" c 1 3
mknod "$root_stage/dev/urandom" c 1 9
chmod 666 "$root_stage/dev/null" "$root_stage/dev/urandom"
mount -t tmpfs -o mode=1777,size=128m tmpfs "$root_stage/tmp"
chroot "$root_stage" bash -c 'printf "int x(){return 1;}\n" >/tmp/a.cpp
ccbase=/root/oneplus13-hyperos4-work/tools/android-ndk-r25c/toolchains/llvm/prebuilt/linux-x86_64
"$ccbase/bin/ld.lld" --version
"$ccbase/bin/aarch64-linux-android33-clang++" -### -std=c++17 -shared -fPIC -O1 -flto -fsanitize=cfi -fsanitize-cfi-cross-dso -fvisibility=hidden /tmp/a.cpp -o /tmp/a.so
"$ccbase/bin/aarch64-linux-android33-clang++" -std=c++17 -shared -fPIC /tmp/a.cpp -o /tmp/a.so'
