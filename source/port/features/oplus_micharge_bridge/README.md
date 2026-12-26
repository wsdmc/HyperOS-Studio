# Oplus MiCharge 原生桥接

本模块把 Oplus Charger AIDL V12 的只读充电状态转换为原版 Xiaomi MiCharge AIDL V2。适用于具有这些合约、原有 hal_micharge_default 策略类型及无线充电硬件的目标；由设备组合入口显式启用。它不设置充电电流、电压、温控、寿命模式或无线反充。

纯文件/属性补齐无法解决两套 HAL 的服务名、方法和事件协议差异，因此新增窄范围 HAL，并为原版 miui-services.jar 添加电源事件刷新。SystemUI 仅开放原有高功率 W MAX 的显示分支；不修改安全中心电池页。

## 输入与构建

- sources/ 保存目标系统 libbinder_ndk.so、原版 Oplus Charger V12 和 Xiaomi MiCharge V2 接口库；用于生成具名交易合约和链接，不作为新增库写进 ROM。
- generate_contract.py 根据 Bp 方法实际反汇编提取交易编号，协议标识沿用接口中的原值。
- 使用 tools/toolchain.sh 配置的 Android NDK，执行 bash features/oplus_micharge_bridge/build.sh。产物是 ARM64、16 KiB 页对齐的 prebuilt/odm/bin/hw/vendor.oplus.micharge-bridge。

## 集成

1. 通过已加载 tools/tools.sh 的隔离补丁进程 source apply.sh PROJECT。它预检 Oplus 依赖、竞争 MiCharge 服务、策略类型及 metadata，再安装 binary/RC/VINTF。
2. 对原版 Apktool 解码目录运行：

       python3 features/oplus_micharge_bridge/patch_framework.py --decoded DECODED_MIUI_SERVICES --record RECORD.json
       python3 features/oplus_micharge_bridge/patch_systemui.py --decoded DECODED_SYSTEMUI --record RECORD.json

   修改的 DEX 条目由 record 返回，不猜测固定 DEX 序号。当前原包分别是 classes.dex、classes3.dex。
3. 由统一 APK/JAR 流程使用原版 Apktool 构建并只替换这些 ZIP 条目，zipalign 后恢复原始 Signing Block，不重新签名。保留旧 Signing Block 不等于新内容具备原始密码学签名；依赖当前 ROM 既定的完整性处理，必须在 DSU 确认加载成功。
4. 将 config/micharge-oplus.cil 纳入统一 vendor policy 编译；bundle TSV 的 load 只验证与载入描述，不能代替策略编译。

ODM 新增三项文件及打包 contexts/fsconfig，并合并运行时 odm_file_contexts。复用原有 MiCharge exec/domain 和 Charger service 标签。system_ext 修改 miui-services.jar / SystemUI.apk；vendor 修改编译策略。配置路径只通过公共 profile API 获取。

## 行为

- getChgConfig(30, "Update", 1) 的 uiIconType / ppsCharging / fastCharge 决定普通、快充或极速充电档位；uiPower / cpaPower / ppsChargePower 提供功率，没有读数时显示不可得或零，不补造 55 W / 100 W。
- USB、AC、无线 online 决定插拔；Update 接口失效时查询具名 typed getter。无线功率来自 Oplus 无线适配器读数。
- decimal 使用 Oplus 当前一秒百分比片段，按 BatteryService 同源的 capacity 节点校验 UI 电量；Oplus getPsyBatteryLevel 的原始电量不能作为显示基准。优先将片段斜率转换成 Xiaomi 十秒增量；端点相等但前后采样确有增长时使用实测斜率，静止、失效和拔插时清空历史。
- framework 监听 power_supply 与 BATTERY_CHANGED，事件后最多三十次 500 ms 探测（15 秒协议爬升窗口），第一次延迟 250 ms；档位或功率变化重发原有广播。退出快充时重置 decimal 会话。
- 充电控制 setter 返回 unsupported；未映射 getter 返回空值，通用控制能力为 false。

## 验证与限制

2026-11-04 ARM64 编译、ShellCheck、bash -n、Python AST 均退出 0。生产 C++ 的 ASan/UBSan host 模拟 Binder 测试覆盖 Update 参数、缓存、33 W 原值、decimal、拔插、无功率值、typed 回退、无线和不可用 HAL。两套 profile 及双 profile 优先级的临时工程连续安装两次，验证幂等、contexts 转义去重、覆盖、注释与文件模式。修改后的原版 smali fixture 全部汇编成功；完整 JAR/APK 构建由集成流程负责。

这不是设备运行结果。原生服务启动、SELinux binder 通行、充电协议实时读数、广播时序和 UI 动画仍需 DSU 验证。Power MAX 表示 HAL 提供的展示能力值，不是瞬时输入功率。

## 撤销

从设备入口移除本模块，回到未加本模块的原包构建输入重建 miui-services/SystemUI。删除本模块新增三项 ODM 文件及对应 contexts/fsconfig，移除单独 CIL 再统一编译策略。不要删除或改动原 Oplus Charger 服务、TEE 标签与独立 FOD 修复；不自动创建回滚备份。

## 来源

协议与转换参考 [Maga-King/OP13HyperOSFix](https://github.com/Maga-King/OP13HyperOSFix) 1.58 的 MiChargeFrameworkBridge / MiChargePresentationHooks。源项目的 AGPL-3.0 许可保存在 LICENSE；该桥接与 patcher 改写为 ROM 原生实现。底包/原包二进制版权仍属于各自权利人，AGPL 不授予厂商二进制的额外再分发许可。

本轮真机：原生服务已在 Enforcing DSU 运行，修正后 getBatteryCapacity 返回 40，与当时系统容量一致；不需要新增容量节点 SELinux 权限。USB 电脑供电时 quick=0、2 W、Oplus decimal=0,0，空小数符合未提供曲线状态。快充头下的实际小数和 UI 动画仍待验证。

当前 SystemUI 接收小数广播不要求 quick=4；桥接在任意已识别快充档位读取有效曲线，不为显示小数伪造充电档位。
