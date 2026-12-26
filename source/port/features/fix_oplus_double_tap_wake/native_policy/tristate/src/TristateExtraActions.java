package com.android.internal.tristate;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.UserHandle;
import android.util.Log;
import android.widget.Toast;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;

/** Optional actions; hardware events stay in the ROM policy, with no polling. */
public final class TristateExtraActions {
    private static final String TAG = "OplusTristate";
    private TristateExtraActions() {}

    public static boolean isExtra(String action) {
        int index = TristateConfig.index(action);
        return index >= 14 && index < TristateConfig.ACTIONS.length - 1;
    }

    /** Returns whether the request was accepted, not whether another app completed it. */
    public static boolean execute(Context context, String action, Bundle extras) {
        if (!isExtra(action)) return false;
        try {
            int user = extras.getInt("user", 0);
            Context target = userContext(context, user);
            switch (action) {
                case "toast":
                    message(context, "三段键：自定义操作已触发"); return true;
                case "wechat_pay":
                    return activity(target, new Intent().setComponent(new ComponentName("com.tencent.mm", "com.tencent.mm.plugin.offline.ui.WalletOfflineCoinPurseUI")));
                case "wechat_scan":
                    return activity(target, new Intent().setComponent(new ComponentName("com.tencent.mm", "com.tencent.mm.plugin.scanner.ui.BaseScanUI")));
                case "alipay_pay":
                    return activity(target, new Intent(Intent.ACTION_VIEW, Uri.parse("alipays://platformapi/startapp?appId=20000056")).setPackage("com.eg.android.AlipayGphone"));
                case "alipay_scan":
                    return activity(target, new Intent().setComponent(new ComponentName("com.eg.android.AlipayGphone", "com.alipay.mobile.scan.as.main.MainCaptureActivity")));
                case "torch_on": case "torch_off":
                    return torch(context, "torch_on".equals(action));
                case "bluetooth_on": case "bluetooth_off": case "bluetooth_toggle": {
                    BluetoothAdapter adapter = context.getSystemService(BluetoothManager.class).getAdapter();
                    if (adapter == null) throw new IllegalStateException("此设备没有蓝牙适配器");
                    boolean enabled = "bluetooth_on".equals(action) || ("bluetooth_toggle".equals(action) && !adapter.isEnabled());
                    if (adapter.isEnabled() == enabled) return true;
                    return enabled ? adapter.enable() : adapter.disable();
                }
                case "record_start": case "record_stop": {
                    ComponentName receiver = new ComponentName("com.android.soundrecorder", "com.android.soundrecorder.receiver.RecordingRequestReceiver");
                    try { target.getPackageManager().getReceiverInfo(receiver, 0); }
                    catch (PackageManager.NameNotFoundException unavailable) { return bridge(context, action, extras); }
                    Intent intent = new Intent("record_start".equals(action) ? "com.android.soundrecorder.RECORDING_REQUEST" : "com.android.soundrecorder.RECORDING_STOP").setComponent(receiver);
                    target.sendBroadcast(intent); return true;
                }
                case "screen_record_start": case "screen_record_stop": case "screen_record_toggle": {
                    ComponentName recorder = new ComponentName("com.miui.screenrecorder", "com.miui.screenrecorder.service.RecorderService");
                    try { target.getPackageManager().getServiceInfo(recorder, 0); }
                    catch (PackageManager.NameNotFoundException unavailable) { return bridge(context, action, extras); }
                    boolean stop = "screen_record_stop".equals(action);
                    if ("screen_record_toggle".equals(action)) stop = screenRecording(context);
                    Intent intent = new Intent().setComponent(recorder);
                    if (stop) intent.putExtra("stop_screenrecorder", true);
                    else intent.putExtra("is_start_immediately", true).putExtra("need_check_audio_permission", true);
                    return target.startService(intent) != null;
                }
                case "camera_secure": {
                    Intent intent = new Intent("android.media.action.STILL_IMAGE_CAMERA_SECURE");
                    if (target.getPackageManager().resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY) == null)
                        throw new IllegalStateException("当前相机没有锁屏拍照入口");
                    PowerManager.WakeLock wake = context.getSystemService(PowerManager.class).newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP, TAG + ":camera");
                    wake.acquire(1500);
                    return activity(target, intent);
                }
                default: return bridge(context, action, extras);
            }
        } catch (Exception error) {
            Log.e(TAG, "extra action failed: " + action, error);
            message(context, "三段键：" + label(action) + "不可用，请检查应用或模块日志");
            return false;
        }
    }

    private static Context userContext(Context context, int id) throws Exception {
        UserHandle user = (UserHandle) UserHandle.class.getMethod("of", int.class).invoke(null, id);
        return (Context) Context.class.getMethod("createContextAsUser", UserHandle.class, int.class).invoke(context, user, 0);
    }

    private static boolean activity(Context context, Intent intent) {
        if (context.getPackageManager().resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY) == null)
            throw new IllegalStateException("应用未安装或没有此功能入口");
        context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        return true;
    }

    private static boolean torch(Context context, boolean enabled) throws Exception {
        CameraManager cameras = context.getSystemService(CameraManager.class);
        for (String id : cameras.getCameraIdList()) {
            CameraCharacteristics info = cameras.getCameraCharacteristics(id);
            if (Boolean.TRUE.equals(info.get(CameraCharacteristics.FLASH_INFO_AVAILABLE))
                    && Integer.valueOf(CameraCharacteristics.LENS_FACING_BACK).equals(info.get(CameraCharacteristics.LENS_FACING))) {
                cameras.setTorchMode(id, enabled); return true;
            }
        }
        throw new IllegalStateException("未找到后置闪光灯");
    }

    private static boolean screenRecording(Context context) {
        // Projection state represents active capture; a floating recorder service alone does not.
        try {
            Class<?> serviceManager = Class.forName("android.os.ServiceManager");
            Object binder = serviceManager.getMethod("getService", String.class).invoke(null, "media_projection");
            Class<?> stub = Class.forName("android.media.projection.IMediaProjectionManager$Stub");
            Object service = stub.getMethod("asInterface", android.os.IBinder.class).invoke(null, binder);
            Object projection = service.getClass().getMethod("getActiveProjectionInfo").invoke(service);
            return projection != null && "com.miui.screenrecorder".equals(projection.getClass().getMethod("getPackageName").invoke(projection));
        } catch (ReflectiveOperationException unavailable) {
            // Fail clearly instead of accidentally stopping/starting the opposite operation.
            throw new IllegalStateException("无法读取录屏状态，请使用单独的开始或停止选项", unavailable);
        }
    }

    private static String label(String action) { return TristateConfig.CHINESE[TristateConfig.index(action)]; }
    private static void message(Context context, String text) {
        new Handler(Looper.getMainLooper()).post(() -> Toast.makeText(context, text, Toast.LENGTH_SHORT).show());
    }

    private static boolean bridge(Context context, String action, Bundle extras) throws Exception {
        int position = extras.getInt("position", 0), user = extras.getInt("user", 0);
        String gesture = extras.getString("gesture", "0");
        if (!action.matches("[a-z0-9_]{1,48}") || position < 0 || position > 3 || user < 0
                || !gesture.matches("0|10|20|30|11|21")) throw new IllegalArgumentException("Invalid action request");
        if (!"custom_script".equals(action) && !requiredPackageAvailable(userContext(context, user), action))
            throw new IllegalStateException("所需应用未安装");
        try (LocalSocket socket = new LocalSocket()) {
            socket.connect(new LocalSocketAddress("op13_tristate_actions", LocalSocketAddress.Namespace.ABSTRACT));
            if (socket.getPeerCredentials().getUid() != 0) throw new SecurityException("Action bridge is not root-owned");
            socket.setSoTimeout(5000);
            String line = action + " " + position + " " + gesture + " " + user + "\n";
            socket.getOutputStream().write(line.getBytes(StandardCharsets.US_ASCII));
            socket.getOutputStream().flush();
            ByteArrayOutputStream reply = new ByteArrayOutputStream();
            for (int count = 0; count < 256; count++) {
                int next = socket.getInputStream().read();
                if (next < 0 || next == '\n') break;
                reply.write(next);
            }
            String status = new String(reply.toByteArray(), StandardCharsets.UTF_8);
            if (!"OK".equals(status)) throw new IllegalStateException(status);
            return true;
        }
    }

    private static boolean requiredPackageAvailable(Context context, String action) {
        String pkg = action.startsWith("clash_meta_") ? "com.github.metacubex.clash.meta"
                : action.startsWith("clash_") ? "com.github.kr328.clash"
                : "breeno_screen".equals(action) ? "com.coloros.directui"
                : "breeno_memory".equals(action) ? "com.coloros.colordirectservice" : null;
        if (pkg == null) return true;
        try { context.getPackageManager().getApplicationInfo(pkg, 0); return true; }
        catch (PackageManager.NameNotFoundException absent) { return false; }
    }
}
