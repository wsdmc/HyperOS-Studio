# Fixture 来源

- `securitycenter/AndroidManifest.xml`、apktool.yml 和 Provider smali 来自本会话 r6 手机管家解码目录。Manifest 保留真实 52 个 Provider，供重复项 52→51 验证。
- `securitycenter/smali_classes3/lh/h.smali` 使用同版 r7 解码类，并按保存的 r6 源码差异恢复原始三个回调。仅作为测试输入，不作为 ROM DEX 载荷。
- `miui-services/.../DisplayPowerControllerImpl.smali` 提取本会话原始 mixed-miui-services 中七个实际目标方法，保留原方法体，仅以最小 class 头承载，用于锚点和汇编测试。

运行时补丁只分析当前工程解码输入。此 fixture 不参与插件应用，不用测试文件覆盖真实 APK/JAR。
