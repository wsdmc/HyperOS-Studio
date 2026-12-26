# 云备份设备 ID 兼容

MIUICloudBackup 在备份准备阶段需要稳定的设备 token。当前移植系统有两个可证实的兼容点，本模块保留应用原有选择顺序，仅处理对应失败。

- 原 WLAN getter 会把 wlan0 地址缺失或 02:00:00:00:00:00 判为异常。内置 helper 先尝试 WifiManager.getFactoryMacAddresses，只接受有效真实地址；失败仍回原 getter。Manifest 和 com.miui.cloudbackup 的 product privapp-permissions 同时补 LOCAL_MAC_ADDRESS/NETWORK_SETTINGS。
- 2026-11-04 真机备份日志显示 canSign=true，但 FindDevice 凭据服务的 cardapp 加载失败并返回空 FID，导致 BackupPrepareTask 在上传前终止。token 来源选择器只捕获 FID getter 的 UnknownDeviceInfoException，精确匹配下面两个空 FID 消息后进入原版已有的真实 MAC fallback：
  - getSecurityDeviceId exception: java.lang.IllegalStateException: null fid returned
  - Unknown Error: null fid returned

其他异常原对象重抛；FID capability 检查、正常 FID、签名服务、TEE 和已有 device_token_v2 均保持原逻辑。没有随机 MAC、伪造 FID、改写 canSign、清 token 或凭据降级。无法取得真实 MAC 时原 getter 仍会报错。此改动只修云备份的设备 token 获取，不能让 FindDevice 或其他应用获得硬件 FID。

patch.py 保留 patch(session, payload, report) 接口，以 getter 语义字符串和 device_token_v2 字段定位，不固定混淆方法名、类名或 DEX 位置。写入前验证 FID、capability、MAC 调用唯一性，保留当前 SDK 判断与原 continuation，只给 FID 调用和结果加异常范围；已有重叠异常范围明确拒绝。使用动态临时寄存器和 range 调用，不依赖固定指令数。重复执行按异常范围、精确消息白名单、原对象重抛及恢复分支判断完整性，支持 DEX 回编后标签变化。已验收的旧版带 CloudBackupCompat 日志分支可原样保留；新版无需输出地址或 token。

用户要求 versionCode=2147483647，保留 versionName；用于拒绝普通低版本覆盖，不阻止同版本或强制降级。统一入口从当前工程载体代码构建，保留其他资源、原 Signing Block 和 META-INF，按 Apktool → 选定 ZIP 成员 → zipalign → 原 Signing Block 流程，不重签；保留签名块不表示修改后的 APK 仍可通过官方完整性校验。

历史验证：5 项控制流、异常范围、幂等、混淆重命名 / 跨 DEX 与歧义拒绝检查通过；从现有实际 decode 读取 DeviceId，在临时夹具只修改来源选择器，cached token 方法保持不变，Apktool 3.0.3 smali 编译成功。记录见 build/null-fid-validation.json。2026-11-04 主流程热更新云备份补丁及 FindDevice NOTZ 后，真机新进程 PID 22660 已完成真实备份：16:56:39 COMPLETE（completed=4/4、failed=0），RESULT_CODE_SUCCESSED，succeedSize=126427973，needRetry=false。短信、通话记录、联系人和系统设置的服务器 pkgFinish 均成功；用户也确认“查找设备 云备份 笔记待办都好了”。运行证据见 devices/oneplus13/session_evidence/runtime-feedback-20261104/cloudbackup/post-hotupdate-verification.json。该结果证明本次备份成功，不代表提供了硬件 FID，也未验证从云端恢复的完整流程。

换机 APK 按用户此前“官方新版已修，暂不改”要求未修改。本模块不包含 FindDevice NOTZ 修复。

撤销应重建原设备 ID 选择器、WLAN getter 和 Manifest，并精确移除本次新增 privapp 权限，保留其他已确认修改。
