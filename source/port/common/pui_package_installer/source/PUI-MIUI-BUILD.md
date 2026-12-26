# PUIInstaller：HyperOS 包名适配

上游：https://github.com/sakurakingfifth-debug/PUIInstaller

源码提交：e5fead755034271eb28d1772d57bd8e34d1a4d8c（2026-11-11 拉取的 HEAD）

源码修改 composeApp/build.gradle.kts 的 applicationId：com.android.packageinstaller → com.miui.packageinstaller。namespace 和所有 com.panl.installer 组件类名不变，versionName 3.7.43 保留，versionCode 按用户要求改为 2147483647。动态 provider authority、AndroidX 生成权限随 applicationId 自动更新。

原因：HyperOS 的 PackageManagerServiceImpl.hookChooseBestActivity 在国内构建中将 APK VIEW 请求显式路由到 com.miui.packageinstaller。用户要求沿用该路由，把本应用内置到 system/priv-app/PackageInstaller 并删除 product 旧安装器。ROM 文件替换与同分区权限白名单由主流程另行处理，本目录构建不修改 ROM、移植框架或手机。

## 重建

`Build-PUI-MIUI.ps1` 使用当前机器的 JDK 21 / Android SDK 37 和仓库 Gradle wrapper 9.8.0，先 assembleRelease，再 zipalign -P 16，最后使用公开 AOSP testkey 签名。路径可通过参数覆盖；传 -SignOnly 可对已构建 APK 完成签名检查。

签名材料来自 AOSP 公共源码，而非用户设备平台私钥：

- https://raw.githubusercontent.com/aosp-mirror/platform_build/master/target/product/security/testkey.pk8
- https://raw.githubusercontent.com/aosp-mirror/platform_build/master/target/product/security/testkey.x509.pem

源码差异：pui-miui-package.patch。

编译记录：pui-build.log。

运行行为和实际安装需要由主流程在当前 DSU 上验证；仅有静态检查或构建通过不代表真机成功。
构建结果：Gradle assembleRelease 成功（46 项任务，19 秒；9 项执行、37 项沿用缓存）。最终 APK 为 pui-miui-out/PUIInstaller-MIUI-3.7.43-2147483647.apk，22221773 字节；签名与 16KB 对齐检查通过。Manifest 的 VIEW、INSTALL_PACKAGE、CONFIRM_INSTALL 三个入口均存在，InstallActivity exported=true。结构化记录见 pui-build-result.json。
