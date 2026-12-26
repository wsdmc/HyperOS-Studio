#!/system/bin/sh
# One-shot post-boot loader. ready=1 means loaded core, ports checked separately.
millet_stat=/proc/millet/millet_stat

millet_fail() {
    setprop sys.millet.bridge.ready 0
    log -t Op13Millet "$1"
    exit 1
}

[ "$(getprop sys.boot_completed)" = 1 ] || millet_fail 'boot not complete'
[ "$(getprop ro.millet.netlink)" = 31 ] || millet_fail 'userspace protocol differs from 31'
[ ! -d /sys/module/millet_oplus_bridge ] || millet_fail 'legacy module already owns protocol'

if [ ! -d /sys/module/millet_core ]; then
    insmod /system/op13-compat/millet_core.ko \
        enable_pkg=1 enable_signal=1 enable_binder=1 || millet_fail 'insmod failed'
    restorecon /proc/millet /proc/millet/* \
        /sys/module/millet_core/parameters /sys/module/millet_core/parameters/* 2>/dev/null || true
fi
[ -d /sys/module/millet_core ] && [ -r "$millet_stat" ] || millet_fail 'loaded module or proc ABI missing'
grep -qx 'protocol=31 abi_data=144 abi_userconf=80' "$millet_stat" || millet_fail 'unexpected Millet proc ABI'
grep -qx 'hooks pkg=1 signal=1 binder=1' "$millet_stat" || millet_fail 'required hooks inactive'
# init property policy remains bool; this grants only core readiness.
setprop sys.millet.bridge.ready 1 || millet_fail 'ready property denied'

millet_ports_ready() {
    grep -q '^SIG owner=1 port=[1-9][0-9]* ' "$millet_stat" &&
    grep -q '^BINDER owner=2 port=[1-9][0-9]* ' "$millet_stat" &&
    grep -q '^PKG owner=5 port=[1-9][0-9]* ' "$millet_stat"
}
millet_count=0
while ! millet_ports_ready && [ "$millet_count" -lt 20 ]; do
    sleep 1
    millet_count=$((millet_count + 1))
done
millet_ports_ready || millet_fail 'core loaded; official monitor ports missing'
log -t Op13Millet 'core loaded and official SIG/BINDER/PKG ports registered'
