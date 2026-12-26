# 欧加相机 OTA 助手

用于将已有欧加相机移植方案适配到新的 HyperOS 4 系统原包。Windows 原生 GUI / CLI，离线构建 Magisk / KernelSU 模块，不需要 WSL，不自动刷入或重启。

当前版本：**v0.4.3，安装模板修正版**。这是实验性适配工具，不是任意机型一键满血移植的保证。

## 感谢

特别感谢 **kde_yyds** 在 crDroid、AlphaDroid 一加相机移植上的工作与贡献；本工具借鉴、使用了相关移植成果。

感谢 **ColorOS陈稀**。

相关上游：

- [dodge-camera-port/patches-crdroid](https://github.com/dodge-camera-port/patches-crdroid)
- [dodge-camera-port/vendor_oplus_camera](https://github.com/dodge-camera-port/vendor_oplus_camera)
- [AlphaDroid-devices/android_device_oneplus_dodge](https://github.com/AlphaDroid-devices/android_device_oneplus_dodge)

本项目不代表上述项目或厂商官方支持。致谢不替代原作者、第三方组件和厂商文件各自的许可条件。

## 下载完整工具与源码

请到 [Releases](https://github.com/Maga-King/oplus-camera-ota-helper/releases) 下载 `OplusCameraOTA-v0.4.3-complete.zip`。其中包含可运行Windows工具、完整源码、全部兼容材料和第三方许可证。不需要旧模块，也不需要Git LFS。

解压后运行 `OplusCameraOTA/OplusCameraOTA.exe`；源码在 `OplusCameraOTA/源码/`，内含构建需要的完整 `assets/`。

只想克隆源码时：

```powershell
git clone https://github.com/Maga-King/oplus-camera-ota-helper.git
cd oplus-camera-ota-helper
```

克隆源码后，从完整Release包的 `OplusCameraOTA/源码/assets/materials.zip` 复制到仓库的 `assets/materials.zip` 即可。网页自动生成的 Source ZIP 不包含这份约1.22 GB材料包。Git仓库不跟踪该大文件，不占Git LFS下载额度。

## 运行

建议使用 Windows x64、Python 3.12，以及 Git LFS。ADB仅在主动读取原厂手机HAL时需要；一般构建不需要连接手机。

```powershell
python -m pip install -r requirements.txt
python app.py
```

在界面选择：

1. **目标 OS4 原包**：想移植到的 HyperOS 4 解包目录。
2. **本机原厂 ROM**：实际手机对应的原厂 ColorOS / OxygenOS 解包目录，不是随便选同SoC机型。
3. **输出目录**：不能放在输入ROM目录内。
4. **HAL导出（可选）**：需要时导入该硬件原厂系统的完整 `dumpsys media.camera` TXT。

点击构建后，选择保存生成模块。请自行备份、刷入和重启验收。输入ROM只读，不修改原包；工具不绑定设备序列号，也不要求手机指纹等于目标OS4。

CLI示例：

```powershell
python app.py --package --os4 "D:\ROM\HyperOS4" --donor "D:\ROM\StockColorOS" --output "D:\CameraOutput"
python app.py --package --os4 "D:\ROM\HyperOS4" --donor "D:\ROM\StockColorOS" --output "D:\CameraOutput" --capture "D:\Exports\camera_vendor_tags.txt"
```

可选ADB读取（手机应运行与原厂取材对应的ColorOS）：

```powershell
python app.py --capture-hal --output "D:\CameraExports"
```

只读取 `dumpsys media.camera` 和属性，不清日志、不切SELinux、不杀相机、不安装、不重启。多台在线设备需要选择或传入 `--serial`；这不是序列号授权。导出可能包含应用使用记录，请勿直接提交原文到公开Issue。

## 实际自动化范围

- 按目标OS4原件做 cameraserver、私有client、YUV、视频缓冲等补丁；不直接将旧核心库整份覆盖到新OS。
- 原厂配置按所选硬件取材，保留三个独立OPlus JAR和共享库XML，不修改小米JAR、bootclasspath.pb。
- 内置修补过的APK、JAR及具名兼容库；大部分vendor/odm内容禁止旧机型兜底，明确例外见 `materials.py`。
- 导入真实vendor tag，或解析原厂CHI声明；只知道段内序号时不会猜运行时段号。
- 镜头声明和实际HAL导出分别记录。配置中的wide字样不等于设备真的有超广角，**并非已自动修完所有机型镜头映射**。
- 安装时与开机时设置属主、权限和标签；保留相机处理链SELinux规则。不会给普通第三方应用统一开放所有权限。
- 模块依赖有效的root模块挂载环境，不自建overlayfs、自挂载链路，不使用DPI轮询修复。

## 已知限制和验证状态

- v0.4.3已通过41项本地测试、Windows打包程序启动及一加13输入的离线完整构建。
- 用户反馈部分设备生成包不可用、将库配置移入旧模块可用。本版恢复旧模块的显式解包和权限流程，并修正ZIP目录/文件权限。**缺少失败设备日志，不能宣布其JAR故障已彻底修好。**
- 13T原件和HAL导出已解析并交叉核对，但没有13T全功能实机验收。
- `libAlgoInterface.so`曾尝试单独换官方版，用户反馈相机故障，已回退。保留原兼容组合；同为8 Elite不等于所有库必然通用。
- 兼容ABI、依赖缺件等检查仍可能阻止构建；这些不是机型授权锁。请保留构建报告，而非跳过错误硬刷。
- 部分HDR属性和具名兼容库来自历史一加13方案，其他硬件的HDR、杜比、AI和后处理仍需实测。

## 从源码打包Windows工具

```powershell
python -m unittest tests -v
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

结果位于 `dist_v043\OplusCameraOTA\`。需要分发整个目录，不是单独EXE。

可选完整离线验收（会构建模块并短暂打开/关闭工具GUI，不操作手机）：

```powershell
python verify_release.py --exe .\dist_v043\OplusCameraOTA\OplusCameraOTA.exe --inputs .\examples\project.json
```

先把示例JSON中的三个路径改成自己的。测试及构建所需二进制基准、补丁片段和兼容材料均在 `assets/`；Python依赖由 `requirements.txt` 安装，用户ROM和可选ADB需自备。

## 目录

| 文件或目录 | 用途 |
|---|---|
| `app.py` / `gui.py` | CLI与图形界面 |
| `core.py` / `materials.py` | 原包解析、取材及文件策略 |
| `native.py` / `advanced.py` | ELF及原生补丁 |
| `configuration.py` / `vendor_catalog.py` | 配置与vendor tag解析 |
| `camera_capture.py` | 可选只读ADB导出 |
| `workflow.py` / `supervisor.py` | 构建编排及报告 |
| `module_template.py` / `assets/install_template/` | 模块ZIP与安装模板 |
| `assets/materials.zip` | 完整具名兼容材料，随Release完整包提供 |
| `assets/baseline/` / `assets/helpers/` | 原生补丁基准与片段 |
| `assets/op13_config_fallback/` | 有限的历史配置兜底，非异机HAL/标定兜底 |
| `docs/` | 中文移植、依赖和工具制作记录 |

## 分发与风险

见 [第三方说明](THIRD_PARTY.md)。没有为整仓库附加一份覆盖所有厂商二进制的开源许可证；公开可见不等于所有材料获得了重新授权。

不提交签名私钥、账号凭据、手机日志、完整ROM或个人照片。模块涉及相机服务与系统库，误用可能导致相机崩溃甚至无法开机，请保留禁用模块/恢复系统的手段。
