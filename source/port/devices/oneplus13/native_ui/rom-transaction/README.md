# 时钟 APK 审核
在随 Windows 或 Linux 交付的 Linux 运行环境执行：
```sh
python3 -B rom-transaction/stage.py --port /path/to/port --project /path/to/current --reference-project /path/to/clean/donor --work /var/tmp/fresh-stage
```
默认处理 AOD 和 SystemUI，可用 --target aod 或 --target systemui。工作目录必须新建、独立于工程和补丁。review_only 表示仅建立候选，无工程写入。--require-ready 可使等待状态退出 3。--signed-dir 的同版、同小米原证书、有效 v3 签回必须保留候选的整个 ZIP 内容及顺序；不修改 Android 的信任策略。ready/operations.json 仅可能含两个对应 APK、匹配的预编译缓存删除和相关现有 metadata 文件，不创建模型/JNI 等外部资源。APK 写入端仍独立复验签名、供体证书和内容。应用入口另外运行 Settings 客户端。
