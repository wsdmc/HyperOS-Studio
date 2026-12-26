# PUI Installer 原生替换

用户指定来源：https://github.com/sakurakingfifth-debug/PUIInstaller ，版本 3.7.43 / 2147483647，提交 e5fead755034271eb28d1772d57bd8e34d1a4d8c。
源码将 applicationId 改为 `com.miui.packageinstaller`、versionCode 改为用户指定的最大值 `2147483647`，保留 namespace `com.panl.installer` 和原有 Activity。公开 AOSP testkey v1/v2/v3 签名，16 KB 对齐；APK 归档在 `assets/PackageInstaller.apk`，移植时无需联网或重新编译。源码改动见 `source/pui-miui-package.patch`，构建记录见 `source/pui-build-result.json`。

澎湃 `miui-services.jar` 的 APK VIEW 路由固定指定 `com.miui.packageinstaller`。旧 GSI 包名为 `com.android.packageinstaller`，因此 query-activities 有结果而 resolve-activity 无结果。本方案与原生路由直接匹配，不修改 framework。

模块替换 `system/system/priv-app/PackageInstaller/PackageInstaller.apk`，删除 `product/priv-app/MIUIPackageInstaller`；清除 system 安装器旧 OAT、profile、verity 等伴随文件及其 metadata。在 system 同分区新增 `privapp-permissions-pui-installer.xml`，授予 PUI 实际请求的 INSTALL_PACKAGES / DELETE_PACKAGES，删除 product 的旧 MIUI installer 权限块并保留其他权限内容。READ_INSTALL_SESSIONS 在当前 framework 是普通权限，无需特权白名单。

product 权限 XML 按解析出的直接子元素字节区间删除目标块，支持自闭合、同行多个块和不同换行格式；注释、无关块及其字节保持原样。权限目录的无关链接不跟随、不改写；拟删除的安装器目录及 OAT 子树若包含链接或特殊文件，在任何写入前拒绝。使用现有 metadata 工具支持 `DNA_config` / `config`，两者存在时遵循框架的 `DNA_config` 优先级。

`entry.py` 和实际执行器 `run_port_modules.py` 的 privacy 组均在隐私处理之后执行本模块。隐私补丁根据 Manifest application 类识别 PUI，并跳过小米安装器专用代码 patch，防止重复执行误改同包名 PUI。缺少 system 安装器目标时保留 product 并跳过；类型、链接或 payload 身份异常在写入前拒绝。

Windows / WSL 源码同步。原始 ROM 输入保持原样；本模块只修改选中的工作树。APK 编译、签名和离线集成检查与实际启动验证分别记录。

离线验证：`python3 -B common/pui_package_installer/test_integration.py`。测试在临时树运行真实模块与 metadata 工具，覆盖两套 profile、优先级、重复执行、旧文件清理、权限和无关 XML 保留，以及 privacy 对 PUI 与原 MIUI 应用身份的区分；不接触真实 ROM 或设备。

2026-11-11 DSU 临时挂载验证：通用 APK VIEW 已解析到本安装器，SYSTEM/PRIVILEGED 标记及 INSTALL_PACKAGES / DELETE_PACKAGES 授权均有效，用户从文件管理器打开并安装原先失败的 APK 后确认可用。随后模块已应用到当前工程；新镜像的刷机验收独立记录。
