# 一加 13 小米相机 r59

用户于 2026-11-08 明确授权以后直接复用指定 r59 成品。本模块自带完整 `assets/MiuiCamera.apk`，只复制该固定 APK，不解码、不重编译、不重新签名。它与一加 `camera_c17` 是两个独立应用模块；此模块不会写入一加相机、共享 provider、HAL、系统身份或设备 XML。

通过现有框架执行：

```bash
bash port_main.sh --project-dir /path/to/project devices/oneplus13/xiaomi_camera
python3 devices/oneplus13/entry.py apply --project /path/to/project --record /path/to/records --phase xiaomi-camera
```

组合入口将 `xiaomi-camera` 放在一加 `camera` 阶段之后。模块不需要研究目录、本机来源配置或额外环境变量；结果写到 `get_config_path('xiaomi-camera-manifest.json')`。依赖现有 Bash/Python 3.10+、coreutils、框架 metadata/signing-block 工具以及 PATH 中的 `aapt2`；aapt2 仅检查应用身份。

固定素材为 565,540,644 字节、`com.android.camera`、680022300 / 6.8.002230.0，包含 10 个 DEX。原 Manifest、META-INF 和 4096 字节 Signing Block 已与原包逐字节对照相同。保留签名材料不代表修改后的内容通过原厂密码学签名校验，仍沿用当前移植环境的既有完整性兼容流程。

目标限定当前 `product/app/*/MiuiCamera.apk` 或 `product/priv-app/*/MiuiCamera.apk` 中唯一一个。支持应用所在目录更名，不绑定小米机型代号；两个目标、同目录额外 APK、错误包名、符号链接、缺失或冲突的目标精确 metadata 都在写入前失败。APK 不存在时警告并跳过，不新建未知位置的应用。当前目标版本可不同，因为这里执行明确授权的固定成品替换，不宣称对目标版本进行了源码适配。

替换保留当前 APK 的 inode 所有者、模式、支持的扩展属性和原 metadata 字段。metadata 路径由 `get_part_contexts_path` / `get_part_fsconfig_path` 提供，兼容框架两套 profile；缺少既有目标精确 contexts/fsconfig 的工程会明确拒绝。没有新增分区载荷，也不改设备特性 XML。

应用替换后只清理下列确切文件及对应 metadata：

- `MiuiCamera.apk.fsv_meta`、`.apk.prof`、`.apk.bprof`，以及两个 profile 的 `.fsv_meta`。
- 同目录 `oat/{arm,arm64,x86,x86_64,riscv64}/MiuiCamera.{odex,vdex,art}` 及各自 `.fsv_meta`。
- 当前输入 APK 与固定 r59 实际次级 DEX 成员所对应的 `MiuiCamera-classesN.{odex,vdex,art}[.fsv_meta]`；每次从两份归档读取 DEX 名称，不按固定 DEX 数量或宽泛通配符删除。

未知文件、其它 APK 的缓存和空目录保留；同名应为文件的位置若是目录或符号链接则拒绝。metadata 即使只有已缺失文件的残留条目也会清理，通过公共 `partition_metadata.remove_prefix/write_lines` 处理、保留注释并去重。删除经公共 `remove_path_if_exists`。已是相同 r59 时不重写 APK，重复执行不会追加条目。

所有候选、路径、工具和 metadata 先准备，再写工作树；提交前再次检查输入文件状态以发现并发改动。提交不是跨文件事务，磁盘错误可能造成部分完成，应解决后重复执行。临时目录由框架约束在当前配置目录并自动清理，不保存自动备份。

研究记录确认正常更新链曾下载并存储 67 个不同照片水印 ID 和 video127，用户确认列表齐全。云水印 ZIP 仍通过正常应用私有下载获得，不能将该结论理解为 67 项全部离线内置或每个模板都已逐一实拍。传奇/徕卡与人像所需 35+6 项模型和 native 资产已包含在 APK 中，不再迁入系统库。最终组合 ROM 的冷启动、共享相机服务交互和所有模板成片需要按实际设备结果判断。

2026-11-08 已在当前 APK 与 metadata 的临时工程完成 15 组验证及两组多 DEX 缓存专项：config 和 DNA_config 两套各执行两次，APK 字节等于指定 r59，第二次 APK inode/mtime 和 metadata 不变，原 owner/mode/xattr 保留；应用目录改名和移入 product/app 通过。13 类旧缓存精确清理（包含 classes2/10），9 类其它/未知文件及 metadata 保留（包含 classes0/01/999 和未知后缀）；缺 APK 安全跳过。两个目标、额外 split、错误包名、坏 ZIP、目标/配置/缓存符号链接、缓存目录、缺失/冲突 metadata 和提交前并发改动都如预期拒绝。Bash 语法、ShellCheck 和 Python AST 通过。本轮未操作生产树、手机或 IMG。
