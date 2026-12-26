package research.cwb;

import android.content.Context;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.hardware.display.DisplayManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.Log;
import android.view.Display;
import java.util.HashSet;
import java.util.Set;

/** Same-process observer for the normal-FMQ CWB seam; no sensor subscription. */
public final class CwbSystemObserver {
    private static final String TAG = "Op13Cwb";
    private static final int UNKNOWN = -1, FALSE = 0, TRUE = 1;
    private static CwbSystemObserver instance;
    private final HandlerThread thread = new HandlerThread("Op13CwbObserver");
    private final Handler handler;
    private final DisplayManager displays;
    private final CameraManager cameras;
    private final CwbTorchState torch = new CwbTorchState();
    private final long owner = SystemClock.elapsedRealtimeNanos();
    private long revision, torchGeneration, nextTorchRetry, nextDiagnostic, lastDiagnosticTime;
    private boolean closed, displayRegistered;
    private CameraManager.TorchCallback torchListener;
    private int displayOn = UNKNOWN, flashClear = UNKNOWN, observeResult, pumpResult;
    private long displayId;
    private String lastDiagnostic = "";

    public static synchronized boolean attach(Context context) {
        if (instance != null) return true;
        try {
            System.load("/system/lib64/libop13_cwb_runtime_v2.so");
            int rc = nativeInit();
            if (rc != 0) { Log.e(TAG, "Java attach nativeInit rc=" + rc); return false; }
            instance = new CwbSystemObserver(context);
            return true;
        } catch (RuntimeException | LinkageError error) {
            Log.e(TAG, "Java attach failed: " + error.getClass().getSimpleName());
            return false;
        }
    }
    private CwbSystemObserver(Context context) {
        displays = context.getSystemService(DisplayManager.class);
        cameras = context.getSystemService(CameraManager.class);
        thread.start();
        handler = new Handler(thread.getLooper());
        handler.post(tick);
    }
    private final DisplayManager.DisplayListener displayListener = new DisplayManager.DisplayListener() {
        public void onDisplayAdded(int id) { publish(); }
        public void onDisplayRemoved(int id) { publish(); }
        public void onDisplayChanged(int id) { publish(); }
    };
    private void recoverObservers(long now) {
        if (now < nextTorchRetry) return;
        nextTorchRetry = now + 5000;
        if (!displayRegistered && displays != null) {
            try { displays.registerDisplayListener(displayListener, handler); displayRegistered = true; }
            catch (RuntimeException error) { Log.w(TAG, "Display listener retry: " + error.getClass().getSimpleName()); }
        }
        if (torch.valid() || cameras == null) return;
        // Fence queued callbacks from the old registration before replacing it.
        final long generation = ++torchGeneration;
        torch.invalidate();
        try {
            if (torchListener != null) cameras.unregisterTorchCallback(torchListener);
            torchListener = null;
            Set<String> inventory = new HashSet<>();
            String[] cameraIds = cameras.getCameraIdList();
            for (String id : cameraIds) {
                Boolean flash = cameras.getCameraCharacteristics(id).get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
                if (flash == null) throw new IllegalStateException("unknown flash inventory");
                if (flash) inventory.add(id);
            }
            // No cameras is a transient service failure on this physical phone.
            if (cameraIds.length == 0) throw new IllegalStateException("empty camera inventory");
            torch.replace(inventory);
            torchListener = new CameraManager.TorchCallback() {
                public void onTorchModeChanged(String id, boolean enabled) {
                    if (closed || generation != torchGeneration) return;
                    torch.changed(id, enabled); publish();
                }
                public void onTorchModeUnavailable(String id) {
                    if (closed || generation != torchGeneration) return;
                    torch.unavailable(id); publish();
                }
            };
            cameras.registerTorchCallback(torchListener, handler);
        } catch (Exception error) {
            ++torchGeneration;
            torch.invalidate();
            Log.w(TAG, "Torch inventory retry: " + error.getClass().getSimpleName());
        }
    }
    private final Runnable tick = new Runnable() { public void run() {
        if (closed) return;
        try {
            recoverObservers(SystemClock.elapsedRealtime());
            publish();
            pumpResult = nativePump();
            diagnose();
        } catch (RuntimeException | LinkageError error) {
            Log.e(TAG, "Observer tick failed: " + error.getClass().getSimpleName());
        } finally { if (!closed) handler.postDelayed(this, 500); }
    }};
    private void publish() {
        if (closed) return;
        displayOn = UNKNOWN; displayId = 0;
        try {
            Display display = displays == null ? null : displays.getDisplay(Display.DEFAULT_DISPLAY);
            if (display != null) {
                displayOn = display.getState() == Display.STATE_ON ? TRUE : FALSE;
                displayId = CwbDisplayIdentity.fromUniqueId(display.getUniqueId());
            }
        } catch (RuntimeException error) { displayOn = UNKNOWN; displayId = 0; }
        flashClear = torch.clear();
        observeResult = nativeObserve(owner, ++revision, displayId,
                SystemClock.elapsedRealtimeNanos(), displayOn, UNKNOWN, flashClear, UNKNOWN);
    }
    private void diagnose() {
        long now = SystemClock.elapsedRealtime();
        String facts = "host display=" + displayOn + " id=" + Long.toUnsignedString(displayId)
                + " source=local-uniqueId flash=" + flashClear + " inventory=" + torch.valid()
                + " observe=" + observeResult + " pump=" + pumpResult;
        if ((now - lastDiagnosticTime >= 5000 && !facts.equals(lastDiagnostic)) || now >= nextDiagnostic) {
            lastDiagnostic = facts; lastDiagnosticTime = now; nextDiagnostic = now + 30000;
            Log.i(TAG, facts + " " + nativeStatus());
        }
    }
    public void close() { handler.post(() -> {
        if (closed) return;
        closed = true; ++torchGeneration; nativeLost(owner); handler.removeCallbacks(tick);
        if (displays != null && displayRegistered) displays.unregisterDisplayListener(displayListener);
        if (cameras != null && torchListener != null) cameras.unregisterTorchCallback(torchListener);
        thread.quitSafely();
    }); }
    private static native int nativeObserve(long owner, long revision, long display, long time,
            int on, int fod, int flash, int exclusive);
    private static native void nativeLost(long owner);
    private static native int nativePump();
    private static native int nativeInit();
    private static native String nativeStatus();
}
