# 一加13 C17 原生相机集成

由 devices/oneplus13/entry.py 的 camera 阶段执行，顺序固定为 native → camera → dolby → upstream-policy → policy。默认 apply 与 --all 均包含；单独 --phase camera 也追加已有 upstream-policy/final policy。最终 IMG 构建仍须完整 --all --references 后 pack。

用户于2026-11-05明确接受指定工具的10个预改APK/JAR（7 APK、3 JAR）作为稳定兼容组件复用。它们从 sources/compat-materials.zip 原样提供，不随基线重新修改DEX；不要再将这一来源作为阻塞，也不要将该例外扩大为其它系统APK旧DEX覆盖。

native代码从本次未修改小米原包生成，HAL取本次一加donor；二进制按函数内唯一窗口及分支/地址语义定位，ABI/对象布局变化不能证明等价时停止。原材料例外和每个文件来源写入generation.json。权限基于实际交付APK的manifest与当前framework-res.apk分类生成。保留原签名流程，不重签兼容应用。

## 配置和依赖

config/camera_c17.json（在devices/oneplus13/config下）提供 os4_root、donor_root；OP13_CAMERA_OS4_ROOT、OP13_CAMERA_DONOR_ROOT 环境变量优先。两来源和目标project必须分离，os4必须为未patch的本次原包。默认路径是 E:/MIO/XiaoMi-Release 和 E:/MIO/OnePlus13-ColorOS17；换来源时更新此配置。

依赖Python 3、requirements.txt中的pyelftools/capstone/pycryptodome、patchelf、Android NDK（框架toolchain_resolve_ndk），以及随模块提供的Linux aapt2。可用OP13_CAMERA_PYTHON/OP13_CAMERA_AAPT2选择已配置工具。

默认临时文件位于camera记录目录所在磁盘，显式TMPDIR可覆盖；执行前要求至少8GiB可用空间。安装器临时文件继承同一TMPDIR，退出清理本次临时目录。不会复制整个ROM作为备份。

## 分区、权限和策略

system文件安装至project/system/system内层。三分区prop写入所有已存在build.prop路径；当前基线有四个目标文件。仅 persist.vendor.camera.privapp.list 和 vendor.camera.aux.packagelist 按 system、vendor、odm 当前名单与 camera.props 配方做稳定去重并集，再将同一名单写入各目标，保留本次 Xiaomi 工厂应用并避免分区加载顺序丢失成员；其余属性维持配方覆盖。输入及安装值记录在 property-list-union.json，生成器与安装器复用相机内部并集工具。

替换当前 cameraserver 时保留本次目标 fsconfig 的完整 owner、mode、capabilities 字段，避免把原 gid 2000 改为 0；缺失或冲突 metadata 在写入前停止。其余 payload 及新增文件仍按本模块显式权限和标签写入。动态privapp/default permissions及开机兜底脚本同步metadata，兜底单次执行，失败按包写CameraC17Permissions并返回非零。

camera_rus、camera_process、cam_alog数据目录优先保留当前唯一专属标签，跨分区同路径重复归一；实际冲突明确拒绝。native init规则经config/selinux_bundle.tsv的动态provider交现有common/fix_vendor_avc，final Maga复用已有04-camera-rule的381条，不另起策略引擎。--references全来源处理仍按框架顺序执行。

final policy 通过 importlib 单独加载 install.py 做数据标签归一；安装器按自身目录显式加载 engine/property_lists.py，直接命令和策略加载使用同一工具，不依赖调用方修改 Python 搜索路径。回归覆盖隔离进程加载、真实标签归一/幂等/冲突拒绝以及 build.py、install.py 命令入口。

codec Include 按当前工作树递归检查。若本次未修改的一加原包也在同一个父 XML 引用同一个缺失文件，沿用 Android MediaCodecsXmlParser 对可选 Include 的 NAME_NOT_FOUND 处理，并在 generation.json 的 dolby/inherited_missing_includes 记录证据；不改原引用、不迁入音频配置或修改 APEX。原包存在却工作树缺失、新增引用缺件、Include 环、非法路径或重复杜比声明仍停止。该边界适用于 17.0.202 原包自带的 media_codecs_c2_audio.xml 缺失引用。

## 验证边界

审查阶段两套profile四次完整模块运行、重复生成/安装、native布局变体以及normal/debug原小米secilc编译通过。与杜比合入后的组合验证记录见session_evidence/camera-dolby-integration-20261105。仅离线和选择性临时工程测试不证明真机冷启动、清数据权限恢复或各相机模式已验收。

## 本机构建环境

相机 Python 依赖须安装到执行相机模块的解释器。可执行 `python3 -m venv --system-site-packages /path/to/camera-env`，再执行 `/path/to/camera-env/bin/python -m pip install -r devices/oneplus13/camera_c17/requirements.txt`。完整入口前设置 `OP13_CAMERA_PYTHON=/path/to/camera-env/bin/python`；主入口会传递这个环境变量。仅在另一解释器安装依赖不会满足默认 python3。
