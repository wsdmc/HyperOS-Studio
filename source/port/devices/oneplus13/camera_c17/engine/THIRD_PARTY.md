# 第三方组件与分发说明

本工具使用 Python、PyInstaller、pyelftools、Capstone、PyCryptodome、CustomTkinter，以及其打包依赖。随发行版 `许可证` 目录提供本机安装发行物中的许可证文件；原许可条件仍适用。

- [Python](https://www.python.org/psf/license/)
- [PyInstaller](https://pyinstaller.org/en/stable/license.html)
- [pyelftools](https://github.com/eliben/pyelftools)
- [Capstone](https://github.com/capstone-engine/capstone)
- [PyCryptodome](https://github.com/Legrandin/pycryptodome)
- [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) / [darkdetect](https://github.com/albertosottile/darkdetect)

UI 是 Windows 11 风格，不是 WinUI 3。CustomTkinter 的主题、字体等资源随 onedir 一起带上。

assets 中含逆向补丁基准及原厂文件片段；完整相机模块包含厂商 APK/JAR/库。能技术上打包、原有许可下能够使用，与有权重新分发所有专有文件不是一回事。公开分享前应自行核实原作者/厂商许可；本说明不赋予第三方素材额外授权。

没有联网激活、序列号授权、遥测或后台更新服务。离线构建不调用 ADB。用户主动选择GUI或CLI的可选HAL读取、设备观察功能才访问设备。

感谢 kde_yyds 对 crDroid、AlphaDroid 一加相机移植的贡献，感谢 ColorOS陈稀。仓库作者说明已与 kde_yyds 沟通；该说明不构成对所有厂商及第三方文件的再授权。
