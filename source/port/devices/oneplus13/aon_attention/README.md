# OnePlus 13 HyperOS 4 AON Attention & Air Gesture Integration

Live ROM integration of Xiaomi's gaze keep-awake (`type 4`), look-away early-dim (`type 1`), and vertical air gesture (`type 258`, `v0.2.6` portrait Fusion `240x320` two-frame wrist-flip + palm vertical swipe) onto OnePlus 13 (`project 23821`) SensorHub AON (`vendor.oplus.hardware.camera.aon.IAONService/default`).

Every build performs live patching and compilation against the target ROM inputs:
- `power/patch_miui_services.py`: Live smali patch on `system_ext/framework/miui-services.jar` inside the shared `native_integration.py` session (`0x4d494f01` explicit result magic + signed FPS dim-recovery transport).
- `gate/patch_libandroidfw.py` + `gate/screen_off_gate.S`: Live ARM64 semantic ELF patch on `system/system/lib64/libandroidfw.so` exposing `android.miui:bool/config_aon_screen_off_available` when `ro.miui.support.aon.faceaoc=1`.
- `install_rom.py` + `bridge/`: Live C++20 compilation of `/system_ext/bin/mio_aon_bridge` against the target ROM's `libbinder_ndk.so`, `libsensor.so`, and `libutils.so` (16 KiB aligned), plus `init` RC, explicit-result marker, `ro.miui.support.aon.faceaoc=1`, and enforcing SELinux CIL (`config/mio_aon_bridge.cil`).
