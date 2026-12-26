#!/system/bin/sh
printf '三段键测试状态（只读）\n'
printf 'ROM: %s\n' "$(getprop ro.build.fingerprint)"
printf 'SDK: %s\n' "$(getprop ro.build.version.sdk)"
printf 'SELinux: %s\n' "$(getenforce)"
printf 'Current user: %s\n' "$(am get-current-user)"
printf 'Physical position: '
cat /proc/tristatekey/tri_state
for tri_key in up middle down; do
    printf '%s: %s\n' "$tri_key" "$(settings --user current get secure "oplus_tristate_$tri_key")"
done
printf '未设置的值使用默认：up=silent middle=vibrate down=ring\n'
printf 'Recent policy messages:\n'
logcat -d -t 250 -s OplusTristate:I '*:S'
