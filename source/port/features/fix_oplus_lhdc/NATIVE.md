> 2026-11-09 撤回：用户报告蓝牙采样率和链路质量回归。本功能自动入口与 apply_native 已停用，以下构建/测试为历史记录；不能继续应用或用于当前交付。蓝牙恢复当前版本原包，日志交由 boot_completed RC 的 S 属性。

# LHDC ROM 内置适配（2026-11-04）

## LHDC-NATIVE-001

现象/依据：当前官方 Bluetooth JNI 的 LHDC V5 encoder init/cleanup/reset/flush/send 都是 stub。只改 20→10 ms 不能生成编码流。旧 cold 方案与 OP13HyperOSFix 编码核心相同，但增加 DT_NEEDED 构造器后台线程。正式版 AdapterService.onCreate 不加载 JNI；真实 loadLibrary 在后续初始化方法，且在 AdapterNativeInterface.init 之前。

方案：以当前工程 system/system/apex/com.android.bt.apex 为输入，在隔离目录重建候选。动态定位 AdapterService 内 System.loadLibrary(bluetooth_jni) 后插入 RomLhdcBridge.install。桥接无 constructor、无常驻线程、不改变 libbluetooth_jni.so 字节和 DT_NEEDED。保留其 codecs/协议链，仅在该已识别 V5 stub interface table 上替换完整软件encoder。codec ID 由 SOURCE_CODEC_TYPE_LHDCV5 命名字段推导，DEX 由目标类实际所在目录得出，不固定 classesN.dex。内外 apex_manifest.pb 同步为 jniLibs 增加 librom_lhdc.so，让 App classloader 正式链接 APEX 中的桥接库；backend 仍只在编码初始化时由 APEX namespace 加载。运行时按指令语义和指针引用唯一定位，未匹配则记录具体状态，不写未知位置。

编码源：Maga-King/OP13HyperOSFix 9e0bb4eafcda3564de815778b55fce6cd99476e8 的 lhdc_patch.cpp；接口/包头/时间戳/MTU/间隔对照 EvoX-LHDC/packages_modules_Bluetooth 2d93041eed421fb0042c0178591b298034c944e3 和 external_liblhdc 头文件。普通 20 ms、协商低延迟 10 ms；没有无依据统一改10。去掉了与功能无关的全局log GOT重定向。库liblhdcv5.so无任何libstdc++符号消费者，只移除其无用DT_NEEDED以适配APEX命名空间；不重签APK。

修改分区：system/system/apex/com.android.bt.apex。payload新增lib64/librom_lhdc.so、liblhdcv5.so、liblhdcv5BT_enc.so；只更改内部Bluetooth APK所在DEX。外层路径/uid/gid/mode不变，无外层metadata新增，无新增SELinux规则。APK使用仓库Apktool→目标ZIP条目→zipalign→原Signing Block；APEX复用原模块ext/AVB/zip helpers，以项目现有AVB key重建payload+apex_pubkey，外层Signing Block原样回插。原APK签名材料保留不表示改后内容签名有效。原输入ext只有80个inode且无空余，先增加一个ext group解决inode不足，再resize2fs -M收缩；最终候选135814191字节。

实际结果：build/build-native-apex.json 中45个子命令及真实exit；最终APEX build exit0。24组QEMU+小米bionic实际编码（44.1/48/96/192kHz × 16/24/32bit × 10/20ms）均产生非空帧、包长度不超过MTU、时间戳递增，probe exit0。backend-probe.log保存输出。语法AST、bash-n、ShellCheck通过。host QEMU未使用手机linker namespace，不能替代真实蓝牙进程加载；没有刷写或重启。

应用命令：OP13_LHDC_RECORD_DIR=/path/to/record bash features/fix_oplus_lhdc/apply_native.sh /path/to/project

apply_native.sh 总是读取当前目标 APEX，归档 sources/lhdc-official 和 LHDC_STOCK_APEX 不再决定代码来源。旧 apply.sh 保持 retired。已含正常生命周期桥的当前 APEX 可重复构建，替换 owned 库前先移除旧 inode；未知的早期 DT_NEEDED 桥明确拒绝。

撤销应使用与当前 ROM 版本配套的官方 APEX，重新应用仍需保留的补丁。历史归档不能当作新版恢复输入；本轮不新建回滚副本。

状态：ROM内置候选已构建；未在手机验证Bluetooth进程namespace、真实耳机协商、A2DP HAL PCM transport、长播/重连/通话。现有C17 offload codec能力列表不含LHDC，因此本实现补的是软件encoder，不伪称vendor LHDC offload。音质/失真/耳机解码仍待真机。未读取/挂载/哈希任何交付IMG。


## LHDC-NATIVE-002：APEX JNI 导出缺失（2026-11-04 真机反馈）

已在 DSU 澎湃真机确认：耳机可以协商 LHDCv5、48 kHz/24 bit、A2DP Started，但 Bluetooth 进程没有映射桥接库。手机实际 APEX 已含 3 个库，拉取的 Bluetooth.apk 也含正确的 AdapterService 生命周期调用；因此不是旧包或开关缺失。

15:47:59 用户关开蓝牙后，nativeloader 报 Load librom_lhdc.so using class loader ns clns-shared-10 ... dlopen failed: library "librom_lhdc.so" not found，随后 RomLhdcBridge 捕获 UnsatisfiedLinkError。/linkerconfig/apex.libraries.config.txt 只列 jni com_android_bt libbluetooth_jni.so。仅把文件放到 APEX lib64 不会令应用 classloader 自动看见它。

修复：builder 从官方输入读取内外 apex_manifest.pb 并校验一致，为 protobuf repeated string 字段 9（jniLibs）幂等追加 librom_lhdc.so，保留所有原字段；内层文件仍为 system_file、1000:1000、0644，外层同名 ZIP 条目同步替换。不改全局 native library 搜索路径，不把 backend 声明为公共库。接口与编码实现不变。永久结果由 linkerconfig 在启动时根据 APEX manifest 生成名单；临时验证只把手机现有 JNI 名单追加桥接项后 tmpfs bind，重建蓝牙进程。

本轮正式 APEX 构建 53 条命令全部 exit 0，候选 135814200 字节；manifest 的未知字段保留、幂等、缺失/重复/损坏拒绝测试 3 项通过，AST 和 84 份 bash-n 通过。仓库没有 .git，git diff --check 不可执行，已检查所改文件无行尾空白。证据位于 devices/oneplus13/session_evidence/runtime-feedback-20261104/lhdc。永久 APEX 尚未启动验证；临时名单热测结果待补充。

热测注意：16:07 PID 21317 仍未加载 bridge，并非永久 manifest 修复的反证。root/adbd 与 zygote/应用 mount namespace 不同，根代理第一次 tmpfs bind 只在 root shell 可见；/proc/1914/root/linkerconfig/apex.libraries.config.txt 和 /proc/21317/root 下仍是旧名单。需在 zygote mount namespace 绑定同一 tmpfs 输入，再只重建蓝牙进程，并核对新进程的实际文件视图。此步骤无需重启 zygote 或设备。


16:10 真机热测：根代理在 zygote mount namespace 绑定相同 JNI 名单后，只关开蓝牙，新 PID 22323 同时映射 librom_lhdc.so / liblhdcv5.so / liblhdcv5BT_enc.so。16:10:12 明确输出 encoder backend loaded on demand 和 LHDC V5 ready: 48000 Hz/24 bit q=5 mtu=667 tick=20 ms lossless=0 ota=0x178，Bluetooth crashes=0。这验证了 JNI 导出修复、APEX namespace 及真实 codec init。此时耳机仅连接、Streaming=false，尚无播放/出包验证，不能据此宣称音频已正常。

后续用户开始播放后，playback-frame-check.txt 记录 LHDCv5、Streaming=true、Started，TxQueue dequeue=478、Frames total=478、flushed/dropped/dropouts=0、underflow=0。真实 PCM→软件编码→蓝牙出包已发生，修复前相同 Started 状态 dequeue/Frames 均为 0。后续增长见 playback-frame-followup.txt；用户听感、永久 APEX 下一次启动和长播/重连/通话回归仍需另行确认。

## LHDC-NATIVE-003：正式自动接入遗漏（2026-11-09）

当前手机导出的 32,214,063 字节 APEX 缺少三个 LHDC 库、manifest 的桥接 JNI 导出与 APK 生命周期调用；原 JNI 与此前正常播放的日志候选字节相同。11 月 9 日构建从当前小米原包取 APEX，但 native 阶段遗漏了正式 LHDC builder，后续日志模块只修改 JNI 日志，无法创建这些功能组件。根因是正式功能接入遗漏。既有 run11 IMG 不包含本次修正。

`native_integration.py` 正式 native 阶段现直接调用 `build_native_apex.py`：输入为本次工程的 `system/system/apex/com.android.bt.apex`，先在新建外部 record 下完成候选及内部 APK fresh reopen，再发布到指定工程；日志阶段随后执行。旧 cold `apply.sh` 和 DT_NEEDED 构造器路线保持禁用，不重新交给通用补丁发现器。

仅验证此项使用 `python3 -B devices/oneplus13/native_integration.py --project /path/to/project --record /path/to/fresh-record --lhdc-only --build-only`，去掉 `--build-only` 才替换该工程目标。输入缺失局部跳过，链接、hardlink、未知 helper、重复 owner、歧义 loadLibrary、无法推导 codec、部分桥接及未知 owned 库明确失败。合法既有 helper 保留所在 DEX；正常已修状态不会重写 APK。重复构建精确已修 APEX 得到原字节，安装沿用 `replace_file_if_different`。

内部 APK 使用既有 open/record_entry/finalize/signing 工作流，回编译后重新解码并验证真实指令、codec 与 helper；只登记实际更改的 DEX。原 APK payload inode 的 uid/gid/mode/SELinux context 从当前输入读取并保持，APEX 外部 mode/uid/gid/xattrs 保持，原 JNI 字节与依赖不变。输入在构建或发布前变化则拒绝。保留签名材料仍不等于修改后签名内容有效，不增加全局签名绕过。

本轮离线构建与独立复核结果写入 `coordinator/lhdc-reintegration-20261109`；不构建五分区镜像、不改手机。历史软件编码与正常播放证据不能替代新候选冷启动、长播、重连和通话验收，也不强制 vendor LHDC offload。

实际离线结果：当前32,214,063字节输入经正式native公开入口构建退出0，候选135,814,200字节。33项生命周期与5项manifest/metadata测试、Shell语法/ShellCheck通过。真实fresh APK确认codec19、唯一桥接入口、changed_entries为空；三库、内外JNI导出、APK/manifest与外部属性保持验证通过。候选JNI等于当前输入，四处日志均already_patched，下一公开日志builder安全跳过。两次公开CLI重复安装目标字节、inode和属性不变。首次fresh误拒绝及修复后结果分别保留；未更新手机或已有IMG，runtime_verified仍为false。


## 2026-11-09 LHDC functional bridge retained

Restore the existing lifecycle-triggered LHDC V5 software bridge. The withdrawal applies to Bluetooth HAL/JNI log-code experiments; it does not disable the previously implemented LHDC function. Native composition and apply_native.sh read and dynamically patch the current Bluetooth APEX. The legacy cold apply.sh stays retired. Global S r4 logging settings remain unchanged. This correction modifies only system/system/apex/com.android.bt.apex; no vendor HAL or other APK phases are replayed. New APEX boot/playback acceptance remains pending.
