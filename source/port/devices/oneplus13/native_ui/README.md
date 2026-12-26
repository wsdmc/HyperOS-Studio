# 一加 13 原生界面适配
Windows 和 Linux 的本阶段均从实际工程构建。Settings 客户端仍在 framework.jar 中过滤厂商隐式入口，保留显式入口和其他进程行为；实现与 boot 缓存处理见 settings-client/。

AOD 只调整锁屏编辑器的时钟重叠判断，SystemUI 只调整既有像素计数；不会改动原厂图像分割方法。时钟适配不需要模型、额外 JNI、外部目录或分区 metadata 新条目。旧版已嵌入本地分割 helper 或携带旧专属资源的工程，请用当前原始分区重新建工作树：本阶段不对旧项目做全包回滚。

默认从两个当前 APK 的真实类定位修改并回读，保持原 versionName，实际修改时把 versionCode 设置为 2147483647。无原厂同签且内容吻合的回件时提示时钟遮挡待签，保留当前 APK 与应用缓存；独立的 Settings 分支仍运行。OP13_NATIVE_UI_REQUIRE_READY=1 可要求签回未就绪时非零退出。提供回件的方法见 rom-transaction/README.md。未验证手机启动或锁屏画面。
