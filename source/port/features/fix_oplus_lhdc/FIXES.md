# 2026-11-04 LHDC 真机反馈修复

## 症状与根因

耳机可协商 LHDCv5 48 kHz/24 bit，A2DP 甚至显示 Started，但没有编码帧。实际 Bluetooth.apk 已有生命周期补丁，APEX 内 3 个库齐全；15:47:59 重建蓝牙进程后 nativeloader 明确报 librom_lhdc.so not found。APEX 的 jniLibs 仅含 libbluetooth_jni.so，App classloader 无法链接新桥接库。

## 永久改动

build_native_apex.py 同步为内外 apex_manifest.pb 的 repeated string field 9（jniLibs）追加 librom_lhdc.so，保留其它原字段。先校验内外来源一致、原厂 JNI 声明唯一、protobuf 完整；重复执行不重复追加。内层 manifest 维持 system_file、1000:1000、0644。原有库、codec lifecycle、软件编码逻辑未改。

tests/test_native_manifest.py 三项测试覆盖未知字段保留、幂等、原始 JNI 缺失/重复、损坏字段拒绝。NATIVE.md / README.md 同步说明。

构建候选：devices/oneplus13/session_evidence/runtime-feedback-20261104/lhdc/candidate/com.android.bt.apex。
构建记录：同目录 build/build-native-apex.json；53 条命令全部 exit 0，135814200 字节。AST、3 项测试、84 份 bash-n 通过。无 .git，无法执行 git diff --check；所改文件无行尾空白，无 Python 缓存。

## 热测的 mount namespace 要点

根代理先把仅追加 JNI 名单的 tmpfs 文件 bind 到 /linkerconfig/apex.libraries.config.txt，但 init/adbd namespace 与 zygote/应用不同。root shell 能看到新名单，而 /proc/1914/root 与 /proc/21317/root 下仍是旧名单，因此第一轮关开蓝牙并未应用热修。

根代理进入 zygote64 PID 1914 的 mount namespace 绑定同一 tmpfs 文件，然后只关开蓝牙：
nsenter -t 1914 -m -- mount --bind /dev/op13-runtime-20261104/apex.libraries.config.txt /linkerconfig/apex.libraries.config.txt

不需要重启 zygote 或设备。检查新 PID 的 /proc/PID/root/linkerconfig/apex.libraries.config.txt 才能确认应用真实视图。

## 已证实的真机结果

16:10 新 Bluetooth PID 22323 看到新的 JNI 名单，并同时映射 librom_lhdc.so、liblhdcv5.so、liblhdcv5BT_enc.so。日志：
- LHDC V5 encoder backend loaded on demand
- LHDC V5 ready: 48000 Hz/24 bit q=5 mtu=667 tick=20 ms lossless=0 ota=0x178

Bluetooth crashes=0。此时耳机已连接，Streaming=false、TxQueue/frames=0，尚未开始播放。已证明真实 namespace 加载与 codec 初始化；播放出包、用户听感以及永久 APEX 下次启动仍待验证。

证据在 devices/oneplus13/session_evidence/runtime-feedback-20261104/lhdc，主要文件：
bluetooth-restart-tags.txt、active-lifecycle-evidence.txt、pid21317-native-list.txt、zygote-mount-namespace-evidence.txt、namespace-fix-maps.txt、namespace-fix-logs.txt、namespace-fix-bluetooth.txt。

子代理仅只读手机，全部 bind/蓝牙开关由根代理统一执行。没有新建回滚副本、没有改 IMG 或读回 IMG。

后续用户开始播放后，playback-frame-check.txt 记录 LHDCv5、Streaming=true、Started，TxQueue dequeue=478、Frames total=478、flushed/dropped/dropouts=0、underflow=0。真实 PCM→软件编码→蓝牙出包已发生，修复前相同 Started 状态 dequeue/Frames 均为 0。后续增长见 playback-frame-followup.txt；用户听感、永久 APEX 下一次启动和长播/重连/通话回归仍需另行确认。
