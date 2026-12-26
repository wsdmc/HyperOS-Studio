# IFAA 到一加支付 HAL
统一入口 native_integration.py 从官方 IFAAService.apk 代码构建，保留现有资源；patch.py 按 Binder descriptor 和方法定位，不写死混淆类名或 DEX 号。
交易 1/3/4/9 分别返回支持能力、配置的 IFAA 协议型号、传递 OEM byte[] 命令和当前用户已登记指纹 ID。存在一加 IFingerprintPay 服务才接管；失败保留原服务处理。协议型号来自 oplus_ifaa.props，不修改系统型号。
实际 V1 NDK BpFingerprintPay::ifaa_invoke_command 已验证：transaction 6，byte[] 请求，StatusHeader 后 byte[] 回复。枚举指纹时仅在查询期间清除并恢复 Binder callingIdentity，避免 AppOps UID/package 错配。
Manifest 加 USE_BIOMETRIC（normal）；target SDK36、无 sharedUID 的 platform_app_36 只补精确支付 HAL service find/binder 权限。未增加直接 TEE 设备访问或全局 permissive。
用户要求防普通降版本覆盖：versionCode=2147483647，versionName 保留原值；相同版本、force downgrade 不由此机制阻止。
Java/D8/Apktool 与实际载体构建通过，不重签；不代表支付宝绑定、私有 TA 或受信支付已验证。
撤销：重建该 APK 对应 DEX/Manifest，删除本精确权限片段；不回覆盖整个策略。来源与 ABI 核对见 native-charge-haptics-20261104/ifaa-contract-review.md。
