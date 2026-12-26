# FindDevice 原生 NoTZ 凭据选择

面向包含 DeviceCredentialManagerUnion 和 SecurityDeviceCredentialService 的小米查找设备 APK。由于其原版逻辑在 Android 10 及以上直接宣告支持小米 TZ 凭据，一加上仅补资源、属性或权限不能修正该判断。本模块只将该原生枚举选择器改为返回同枚举的 NONE，由原有代码选择 NoTZ 更新路径、让 TZ 服务正常报告“不支持”。不伪造硬件 FID，不清理账号、缓存或 token，不修改权限和版本号。

入口为 patch.py 的 patch(session, report)。session 必须是 tools/apk_patcher.sh 已打开的 APK 会话；不需要 Java payload。调用方负责选择真实 FindDevice APK、使用官方代码及当前资源载体、最终安装和 metadata 流程。本模块只记录发生变化的 DEX ZIP 条目，不写 ROM 树。其生命周期独立于 CloudBackup 的设备标识回退，故单独维护。

定位跨 smali* 搜索，不固定 classes4、类名或方法名。匹配依据为两条原版联合凭据诊断文本、TZ 服务日志与支持判断、共同调用的无参静态选择器、同枚举的 NONE/TZ 字段，以及 SDK 29 分支的完整寄存器和返回关系。更换混淆类名、方法名、缓存字段名、寄存器、分支标签和 DEX 位置均可匹配；缺少语义、存在歧义或控制流变化时，在任何修改前失败。已是单一 NONE 返回时保持幂等。

集成须沿用 Apktool → 仅替换记录的 ZIP 条目 → zipalign → 保留原 Signing Block，不重签。保留 Signing Block 不代表修改后的内容仍通过原厂密码学完整性验证，系统接纳依赖移植环境现有策略。版本不升高；本功能不属于用户指定拉满版本的 CloudBackup/IFAA。

执行 PYTHONDONTWRITEBYTECODE=1 python3 features/finddevice_notz_native/test_semantic.py 验证重命名与 DEX 移动、二次执行、歧义拒绝及其他方法保留。候选编译和静态定位不等于远程账号服务验证，需主流程更新 DSU 后实际验证查找设备注册、定位与账号服务；本模块自身不会触碰手机。
