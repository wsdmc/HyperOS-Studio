set -e
TASK=/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui
mkdir -p /root/op13-rust-runtime-build/kernel
for p in /mnt/e/MIO/OnePlus13-HyperOS4-work/research/portable-windows-20261110/packages/linux-*.deb; do dpkg-deb -x "$p" /root/op13-rust-runtime-build/kernel; done
rg 'CONFIG_(OVERLAY_FS|SQUASHFS|EROFS|EXT4_FS|VIRTIO_BLK)' /root/op13-rust-runtime-build/kernel/boot/config-*
rg -n 'session_evidence|research/|isolated-research|/usr/lib/llvm|g\+\+|aarch64-linux-gnu|clang|android[0-9]+-clang|ndk' /root/oneplus13-hyperos4-work/port --glob '*.py' --glob '*.sh' --glob '*.json' --glob '!test*' > "$TASK/runtime-build/external-references.txt"
