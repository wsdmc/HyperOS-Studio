#!/usr/bin/env bash
set -euo pipefail
patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
init_port_env "${1:-}"
# project_dir and PORT_SOURCE_DEVICE_FEATURE_FILE are provided by init_port_env.
# shellcheck disable=SC2154
product_target="$project_dir/product/etc/build.prop"
product_patch="$patcher_dir/config/disable_mimotion_pwm.prop"
product_ready=1
for prop_file in "$product_patch" "$product_target"; do
    if [[ -L "$prop_file" ]]; then
        err_print "属性文件不能是符号链接：$prop_file"
        exit 1
    elif [[ ! -e "$prop_file" ]]; then
        warn_print "属性文件不存在，跳过自适应刷新率 Pro 属性子步骤：$prop_file"
        product_ready=0
    elif [[ ! -f "$prop_file" ]]; then
        err_print "属性路径不是普通文件：$prop_file"
        exit 1
    else
        validate_prop_file "$prop_file"
    fi
done
if (( product_ready == 1 )) && ! grep -Eq '^[[:space:]]*ro\.display\.enable_pwm_switch[[:space:]]*=' "$product_target"; then
    warn_print "原包没有 ro.display.enable_pwm_switch，跳过自适应刷新率 Pro 属性子步骤"
    product_ready=0
fi
# shellcheck disable=SC2154
feature_xml="$PORT_SOURCE_DEVICE_FEATURE_FILE"
check_file_exists "$feature_xml"
PYTHONDONTWRITEBYTECODE=1 python3 "$patcher_dir/default_refresh.py" --xml "$feature_xml"

settings_apk="$project_dir/system_ext/priv-app/Settings/Settings.apk"
if [[ -L "$settings_apk" ]]; then
    err_print "Settings APK 不能是符号链接：$settings_apk"
    exit 1
elif [[ ! -e "$settings_apk" ]]; then
    warn_print "Settings APK 不存在，跳过首次默认自定义 120Hz 子步骤"
elif [[ ! -f "$settings_apk" ]]; then
    err_print "Settings APK 不是普通文件：$settings_apk"
    exit 1
else
    bash "$patcher_dir/patch_settings_defaults.sh" "$settings_apk"
fi

if (( product_ready == 1 )); then
    merge_prop_file "$product_patch" "$product_target"
    std_print "已关闭小米自适应刷新率 Pro；保留智能刷新率及原有调光能力声明"
fi
