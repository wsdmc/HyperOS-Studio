# 原生景深时钟适配

发布构建只需要同目录的 `patch_clock.py` 和 `Op13ClockOverlap.smali`；没有整包、ROM DEX、签名材料或运行时注入。输入是当前 APK 的标准 baksmali 输出（完整 APKTool 目录，也可给出含指定所有类的解码树）。用当前原包解析类/方法/字段，动态定位 smali 目录；本期两个原始包在 AOD classes2 和 SystemUI classes3 命中。歧义、已有残缺补丁、字段访问条件不符、未知语义均停止。

```sh
python3 -B patch_clock.py --target aod --smali-root "$decoded" --probe
python3 -B patch_clock.py --target aod --smali-root "$decoded"
python3 -B patch_clock.py --target aod --smali-root "$decoded" --check
```

`systemui` 用法相同。`--probe` 只读，接受支持的原始或已经应用状态；`--check` 只读，只接受已经应用状态。再次 apply 不写文件。重编需要把 AOD 的同包新类编入 CalculateWorker 所在的**既有 DEX**，并按原编号替换该 DEX。无需修改资源、manifest 声明、策略或系统库。本功能不负责构建载体和 versionCode。

- AOD 仅限 `com.miui.aod:keyguardeditor`。本版 `CalculateWorker.checkBitmapInTargetRect` 在成功取位图、采样并得到 `calculateUnAlphaPercent()` 的原结果后插入一个调用。原 Boolean 为 null/true、空 rect、缺失 view/controller、空或错误身份以及异常全部保留原结果。当前 worker 必须与控制器预览 worker 相同，或与六个**精确**时钟 key 之一的 map 值相同。三个 `*_with_notification` 及未知布局名不被允许；同名前缀不能命中。开关逻辑及 `notifyScreenshotCheckListener` 对不支持布局写回 false 的结果均保留。与原模块一致，预览和模板首次放行各记一次日志。
- SystemUI 仅限主进程 `com.android.systemui`。只给共用的整区/边缘计数方法加入口判断：末参数严格大于 0 时返回 0，其他值/进程走原方法。构建时查实静态签名、阈值比较、边缘函数的两处调用和 `updateAvoidStatus` 的四次边缘及一次整区调用、已有空图/矩形处理；不改协程、显示状态或其他包中的同名库。

样本来自 `/home/wsdmc/op13-windows-inputs-20261123/donor`：`product/priv-app/MIUIAod/MIUIAod.apk`（versionCode 22452301）和 `system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk`（202602260）。REA 的 Android/JADX provider 未配置，本次直接用了项目 APKTool 3.0.3/内置 baksmali 和 smali。两个原包的 probe 成功、原包 check 如期失败；实际六个 DEX 全部回编成功，重新提取受影响 DEX 及跨 DEX 的原协程后，两个 check 都通过。

测试记录见 `evidence.json`。对新 DEX 使用 Enjarify 转 JVM 并加载完整 helper 与真实像素方法，运行 41 个断言，包括六模板、供体实际三个通知名称、失败回落和正/零/负阈值。SystemUI 非目标分支与同一原厂 DEX 的原方法逐项比较。宿主测试使用 Android 类型和进程名替身；未运行设备或 Android ART，不能确认手机上的视觉结果。22 个状态/负测覆盖重复应用不写、错误进程常量/通知 key、缺字段、重复类、孤立 helper 和原始计数流程漂移。

```sh
python3 -B tests/smali_states.py --aod "$redecoded_aod" --systemui "$redecoded_systemui"
# 仅宿主行为测试依赖 JDK 与 Python enjarify；构建适配件不依赖 Enjarify。
python3 -B tests/host_clock.py --aod-dex "$rebuilt_aod_classes2" \
  --systemui-dex "$rebuilt_ui_classes3" --stock-systemui "$original_systemui"
```
