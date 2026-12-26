#!/system/bin/sh
tri_check_contracts() {
    tri_root=$1
    while IFS='|' read -r tri_property tri_expected; do
        [ -n "$tri_property" ] || continue
        [ "$(getprop "$tri_property")" = "$tri_expected" ] || abort "ROM 不匹配：$tri_property；请从当前 ROM 重新自动 patch"
    done < "$tri_root/contracts/properties.txt"
    while IFS='|' read -r tri_target tri_bytes tri_entry tri_header; do
        [ -n "$tri_target" ] || continue
        [ -r "$tri_target" ] || abort "缺少当前输入：$tri_target"
        [ "$(wc -c < "$tri_target" | tr -d ' ')" = "$tri_bytes" ] || abort "载体已变化：$tri_target；请重新构建测试包"
        unzip -p "$tri_target" "$tri_entry" | dd bs=1 count=112 2>/dev/null | cmp -s - "$tri_root/contracts/$tri_header" || abort "DEX 已变化：$tri_target/$tri_entry；请重新自动 patch"
    done < "$tri_root/contracts/dex.txt"
}
