#!/bin/bash
# Sourced by apply.sh; standard validation and mutation helpers come from tools.sh.

validate_displayfeature_color_props() {
    local source_file="${1:-}"
    local target_file="${2:-}"
    local candidate
    local key
    local value
    local seen=0
    DISPLAYFEATURE_COLOR_PROPS_READY=false

    if [[ -z "$source_file" ]]; then
        skip_print "未指定设备色温属性，跳过色温入口属性"
        return 0
    fi
    for candidate in "$source_file" "$target_file"; do
        if [[ -L "$candidate" || ( -e "$candidate" && ! -f "$candidate" ) ]]; then
            err_print "色温属性路径必须为普通文件：$candidate"
            return 1
        fi
        if [[ ! -e "$candidate" ]]; then
            warn_print "色温属性来源或目标缺失，仅跳过属性子步骤：$candidate"
            return 0
        fi
    done
    if ! rg -q '^[[:space:]]*[^#[:space:]]' "$source_file"; then
        warn_print "色温配置没有能力条目，仅跳过属性子步骤"
        return 0
    fi
    validate_prop_file "$source_file" || return 1
    # A supplied profile expresses device capability. Do not import arbitrary props.
    while IFS= read -r candidate || [[ -n "$candidate" ]]; do
        candidate="${candidate%$'\r'}"
        [[ "$candidate" =~ ^[[:space:]]*(#|$) ]] && continue
        key="${candidate%%=*}"
        value="${candidate#*=}"
        key="${key//[[:space:]]/}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        case "$key" in
            ro.vendor.colorpick_adjust|ro.vendor.all_modes.colorpick_adjust) ;;
            *) err_print "色温配置包含不支持的属性：$key"; return 1 ;;
        esac
        if [[ "$value" != true ]]; then
            err_print "色温能力配置必须显式为true：$key"
            return 1
        fi
        seen=$((seen + 1))
    done < "$source_file"
    if [[ "$seen" != 2 ]]; then
        warn_print "色温配置未提供完整两项能力，仅跳过属性子步骤"
        return 0
    fi
    for key in ro.vendor.colorpick_adjust ro.vendor.all_modes.colorpick_adjust; do
        if rg -q "^[[:space:]]*${key//./\\.}[[:space:]]*=" "$target_file"; then
            value="$(read_prop_value "$key" "$target_file")" || return 1
            if [[ "$value" != true ]]; then
                err_print "目标色温属性与设备配置冲突：$key=$value"
                return 1
            fi
        fi
    done
    DISPLAYFEATURE_COLOR_PROPS_READY=true
}

install_displayfeature_color_props() {
    local source_file="${1:-}"
    local target_file="${2:-}"
    validate_displayfeature_color_props "$source_file" "$target_file" || return 1
    if [[ "$DISPLAYFEATURE_COLOR_PROPS_READY" == true ]]; then
        merge_prop_file "$source_file" "$target_file" || return 1
        std_print "✅ 已按设备配置启用自由色温及基础模式色温入口"
    fi
}
