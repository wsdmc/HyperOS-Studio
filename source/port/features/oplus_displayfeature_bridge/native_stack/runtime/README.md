# 显示运行库源码构建

`build.py` 从本目录的自研源码、本次 ColorOS 模型/滤镜、本次工程链接库重新编译 v0.6 使用的 HAL、STC/seed 和 CWB。不读取研究工作区、旧构建日志或冻结 SO，不修改输入工程。

```sh
python3 -B features/oplus_displayfeature_bridge/native_stack/runtime/build.py \
  --project "$PROJECT" --output "$STAGE/runtime" --ndk "$ANDROID_NDK_ROOT" \
  --coloros "$DISPLAYFEATURE_COLOROS_ROOT" --profile "$DISPLAYFEATURE_PROFILE" --test
```

构建要求 Linux/WSL、Python 3.9+、Android NDK r25c。`--test` 另需主机 gcc/g++，运行现成的 ASan/UBSan 集成回归。输出目录必须是新目录或空目录，并与源码、NDK、工程和 ColorOS 输入分开。失败以非零状态返回；成功才生成 `manifest.json`。`commands.json` 保留每条实际命令、输出和退出码。

能力 `.props` 必须显式包含：

```properties
DISPLAYFEATURE_CAPABILITY_PROFILE=op13-coloros17-v06
```

这只选择已验证的唯一组合，不是任意硬件覆盖开关。`capability_contract.json` 约束 SM8750/23821、Main_1_3、1440×3168、指定截图区域、亮度段/IR 算法及 STC 配置。CWB 运行时每次服务连接仍检查 `ro.boot.prjname=23821`、`ro.board.platform=sun`、PanelFeature V1 返回 `A0019/P_3`，未知状态保持关闭。更换硬件需要新增经过验证的实现与 profile，不能仅修改标识绕过。

|工程相对安装路径|源码构建产物|
|---|---|
|`odm/lib64/hw/displayfeature.default.so`|`artifacts/displayfeature.toolbox-v04.so`|
|`vendor/lib64/libop13_stc_candidate.so`|`artifacts/libop13_stc_toolbox_v04.so`|
|`system/system/lib64/libop13_cwb_runtime_v2.so`|`artifacts/libop13_cwb_runtime_v3.so`|

system 布局由当前 `libbinder_ndk.so` 所在位置唯一判定；平铺工程用 `system/lib64/...`。manifest 的 `files` 键是实际工程相对目标，值相对输出目录。已有 HAL 必须具有自研桥标记，未知原生 HAL 拒绝覆盖；没有 HAL 时作为自研新文件生成。STC 原有四项及顺序原样保留，仅新增 `libop13_stc_candidate.so` 的 ProcessingOrder 5。原厂 XML 引用但原厂镜像缺少的 `libdisplaycolorfeature.so` 保持原状。

构建依赖如下：

- 当前工程 `vendor/lib64/{libc++,libbinder,libutils,libsdm-disp-vndapis}.so` 与 system `libbinder_ndk.so` 用于链接。依赖必须是 arm64 ELF，链接启用 `--no-undefined`，完成后核对导出接口和动态依赖。
- 当前工程与本次 ColorOS 的 `vendor/lib64/sensors.qsh.so` 按唯一符号检查 QTimer 时间源/校正、RAW 时间戳及高 PWM 事件派发；只归一化由链接地址导出的静态对象位置，选定方法的成员偏移和控制流保持严格。`libutils.so` 的 BOOTTIME 与 `vendor.oplus.hardware.cwb-V2-ndk.so` 的两项检查仍按 `vendor_abi_contract.json` 中的有限可执行范围执行。缺少或歧义符号、未知实现直接失败，不计算摘要、不复制整库。
- 本次 ColorOS `my_product/etc/fusionlight_profile/fusionlight_Main_1_3.json` 现场生成模型 include；`odm/etc/PanelChaplin/Game_{Vivid,HighDynamicRange,OldMovie}_Fliter.txt` 现场生成完整三套 4913 项滤镜。模型 JSON 不需要安装给 CWB，本实现没有模型文件加载入口。
- **36 项个体 W_VIEW 校准不包含在源码或生成模型内**，由 SensorFeature tx2 在运行时读取并检查完整性和正有限数值。模型中的 `LightLeakageGolden` 是厂商机型模型，不是手机个体校准。

本目录保留最终 toolbox HAL、STC、CWB v3 源码，仅调整本地 include 路径，不运行任何 materialize 脚本。原源码对应关系见 `source_provenance.json`；公开 STC 头和 cJSON 许可证在 `LICENSES/`。普通/专家色温、护眼/淡彩/黑白、三态调光、工具箱、seed 和 CWB 使用同一份已实测状态逻辑。

CWB 明确限制 RAW handle `0x6a5`、alias handle `0x106a5`，AIDL event stride 96（时间戳 0、handle 8、type 12、tag 16、payload 24），转换事件 stride 104。本目录保留每批转换内容检查和会话/时间戳拒绝逻辑；当前 `libsensorservice.so` 的接点和 BTI 安全 X16 跳转由上层 ELF 补丁器检查与生成，不能单独安装本运行库代替该步骤。

上层安装器还需合并 Java 接点与实际服务域 SELinux：system_server→显示 HAL→composer 的抽象 socket，HAL/composer→PanelFeature，system_server→CWB/SensorFeature/只读 PanelFeature 的 service_manager 和 Binder 权限。库标签分别沿用当前 ODM/vendor 库与 system_lib_file；目录和文件 metadata 由框架统一写入。本构建器不修改策略或配置。

v0.6 真机 CWB 成功与工具箱用户实测来自已有交接证据；本次重新构建验证是离线编译、ELF 和主机回归，不作新的手机验证声明。CCT 只保留数学支持，没有事件订阅，不宣称智能色温实现。本轮不新增 LTPO、温控或 HDR 策略。同步 Binder 调用仍可能等待厂商服务；取消路径保护后续提交，但无法撤回已发出的厂商事务。
