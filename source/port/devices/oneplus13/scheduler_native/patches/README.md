# 当前输入 APK/JAR 补丁

统一入口：

```sh
python3 -B patches/patch_decoded.py --kind securitycenter --decoded "$SESSION/decoded" --session "$SESSION" --record "$RECORD/securitycenter.json"
python3 -B patches/patch_decoded.py --kind miui-services --decoded "$SESSION/decoded" --session "$SESSION" --record "$RECORD/miui-services.json"
```

`--session` 是原 `apk_patcher.sh` 已打开的会话。入口只分析和修改当前 Apktool 解码内容，以及追加正确的 `changed.entries`；不会打开/重签 APK，不改变签名材料，不复制旧 DEX。实际编译、ZIP 选定条目更新、zipalign 与原 Signing Block 回插继续由原工具负责。

同一 archive 的所有分析先完成，再写解码文件，避免锚点失败时只做一半修改。报告中的 `changed_files` 是本次实际改变，`required_entries` 是本补丁拥有的 DEX/Manifest 条目；会话原有条目保留。文件和条目索引从实际 smali 根目录得出，支持非固定 classesN.dex。

## 手机管家

- 通过刷新设置字符串、60 Hz 常量、参数签名、进入/退出和写入方法调用关系定位省电刷新逻辑。三个省电回调变为 no-op，保留设置写入工具及其他功能。没有写死混淆类或方法名。
- 根据重复 authority、相同声明属性/权限、直接继承及 query 委托返回关系，去掉冗余父类 Provider 声明；其余 Manifest 字节保持。不存在重复项则不修改 Provider。
- Manifest 与 apktool.yml 的 versionCode 设为 2147483647，versionName 保留。
- Apktool 重新解码会把版本属性提取到 apktool.yml；当前 yml 已为最大版本且 Manifest 没有该属性时保持原样，避免重复运行产生无意义 APK 重建。
- 不依赖 smali 注释判断重复执行：已编译再解码的 APK 根据保留的配置/写入行为和三个空回调识别已完成状态。
- `resource_compile.py` 仅为 aapt2 编译准备，把当前解码中已知私有的 `message_progress_dialog_top_padding` 引用加上 `@*android:` 限定。它不追加资源条目；最终 APK 的 `resources.arsc` 及其余未选择条目仍来自原包。

## miui-services.jar

复用 r6 已真机验证的七个目标方法和三个 helper。省电额外亮度上限移除；热、电池、HDR/OPR 与手动白名单上限须为有限正数。屏幕输入亮度 0/-1 的语义保留。

框架类和方法名有稳定语义，使用其方法边界及现有指令锚点，不猜新版本控制流。不依赖 `.line` 编号；预期指令布局改变时明确失败。重复执行会确认三个 helper 与调用点完整，允许汇编器重命名标签，不只看标记。没有修改 framework.jar。

## 验证范围

`tests/archive/test_patch_decoded.py` 使用真实方法片段与 Manifest fixture，覆盖首次应用、去注释后重跑、混淆类/方法改名、DEX 根目录移动、不相关刷新 writer、异常锚点不产生部分改动，以及 helper 被修改的失败情况。

`tests/archive/current-input-verification.json` 记录：插件生成的七个亮度方法及三个 helper 与 r6 真机版本指令语义一致；完整 r7 解码目录能识别已完成 APK 补丁。

`tests/archive/assemble/results.json` 记录：原 Apktool 3.0.3 对实际修改后 smali 汇编退出 0；重新解码后 APK 刷新类与 JAR 亮度类仍能识别已完成。该检查不等同于完整 APK 资源构建、签名块保留或原生插件真机安装；这三项由主插件集成验证。

`tests/archive/finalize_validation.py` 用于完整原归档的上游 finalizer 验证：实际 ZIP 内容差异须恰好为选定条目，APK Signing Block 与原资源按字节比较，不计算摘要，也不重新签名。验证记录写入对应隔离构建会话的 `archive-validation.json`。

本次完整一键插件的构建结果汇总在 `native-plugin/records/archive-complete.json`：手机管家仅 Manifest/classes3.dex 改变，原 4096 字节 Signing Block 和 resources.arsc 保留；miui-services.jar 仅 classes.dex 改变，其余 ZIP 条目保留。该结果证明构建与归档处理，不代表已将原生镜像刷入真机。
