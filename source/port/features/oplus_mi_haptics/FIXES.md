# 2026-11-04 原生适配记录

触感：Xiaomi 7 按来源映射到 OnePlus 2，其余 0–12 保留；显式强度转换后转发 STRONG；长效果按原始长度分类；单 worker 完成回调支持取消/替换；来源 RTP 清单与编译合约必须一致。具体语义、作用域和撤销见 README.md。

验证来源：E:/MIO/OnePlus13-HyperOS4-work/research/native-charge-haptics-20261104/ 中 build-final、host-tests、static-install-tests、smali-fixtures-final-v2 记录。均为主机验证与临时工程验证，未执行设备运行验证，也未在真实 project 应用本模块。


## Runtime feedback 2026-11-04

- Read-only device evidence confirms preload is already mapped. Private RTP requests reach the HAL; missing preload is not the explanation.
- Only sys.haptic.motor was present, and it was set after boot_completed. Added a pre-zygote scene contract to prevent cached motor-capability failure and long one-shot fallback.
- Added official slider short preview, continuous feedback scale, exact SystemUI scene routes, Settings single-motor preview and main video playback.
- All changes remain in this feature. Parent native integration owns APK/JAR sessions, original signing-block preservation and DSU hot tests.
- New candidate tests are build/assembly/idempotence only. Physical strength, envelope and all scene coverage still require device observations.

## Keyboard balance candidate 2026-11-04

Real iflytek requests use source7; the composite reference maps7→2, which was missing. Added that exact HAL route, preserving source-keyed per-effect consumption and calibrated800..2400. Actual Xiaomi/Oplus HAL disassembly validates strength ordering and shows perform STRONG does not overwrite periodic magnitude. No global gain increase; no app-specific package logic. ARM64 build and ASan/UBSan Binder regression pass. Physical keyboard feel and other source7 scenes remain pending parent deployment. Four patch APIs are unchanged; the separate slider preview patch remains opt-in at integration.

## Notes all-done candidate 2026-11-04

Actual Notes emitted206 for all completion paths while Settings correctly previewed171. Source205 and171 RTP are byte-identical. The composite reference and current Notes both retain todoAniWorker for all-done. Added patch_miui_framework(session,report) with package+thread+source206 guard→205 in shared HapticFeedbackUtil; preserves single-item206, original enable gate and delegation. No Notes APK, HAL or gain changes. Current complete miui-framework assembly and idempotence before/after jumbo pass. Runtime205/206 split and feel remain pending parent test.
