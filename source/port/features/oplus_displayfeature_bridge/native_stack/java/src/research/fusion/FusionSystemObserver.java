package research.fusion;

import android.content.Context;
import android.hardware.display.DisplayManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Process;
import android.util.Log;
import android.view.Display;

/** Forwards genuine framework display-power events to the official algorithm. */
public final class FusionSystemObserver implements DisplayManager.DisplayListener {
    private static final String TAG = "OP13FusionLifecycle";
    private static FusionSystemObserver instance;
    private final DisplayManager displays;
    private final HandlerThread thread;
    private final Handler handler;
    private int appliedState = -1;

    private FusionSystemObserver(DisplayManager manager) {
        displays = manager;
        thread = new HandlerThread(TAG, Process.THREAD_PRIORITY_BACKGROUND);
        thread.start();
        handler = new Handler(thread.getLooper());
    }

    public static synchronized void attach(Context context) {
        if (instance != null) return;
        if (context == null) {
            Log.w(TAG, "No system context for Fusion display events");
            return;
        }
        FusionSystemObserver candidate = null;
        try {
            DisplayManager manager = context.getSystemService(DisplayManager.class);
            if (manager == null) throw new IllegalStateException("DisplayManager unavailable");
            // The same library is a current SensorService DT_NEEDED dependency.
            // System.load associates its exported JNI entry with this class loader.
            System.load("/system/lib64/libop13fusionbootstrap.so");
            candidate = new FusionSystemObserver(manager);
            final FusionSystemObserver observer = candidate;
            manager.registerDisplayListener(observer, observer.handler);
            instance = observer;
            observer.handler.post(new Runnable() {
                @Override public void run() { observer.updateDefaultDisplay(); }
            });
            Log.i(TAG, "Official Fusion display-power forwarding attached");
        } catch (RuntimeException | LinkageError error) {
            if (candidate != null) candidate.thread.quitSafely();
            Log.e(TAG, "Cannot attach official Fusion display events", error);
        }
    }

    private void updateDefaultDisplay() {
        Display display = displays.getDisplay(Display.DEFAULT_DISPLAY);
        if (display == null) return;
        int state = powerMode(display.getState());
        if (state < 0 || state == appliedState) return;
        try {
            int result = nativeScreenState(0, state);
            if (result == 0) {
                appliedState = state;
                Log.i(TAG, "Official Fusion panel=0 power=" + state);
            } else {
                // Leave failed desired state unapplied; the next real display
                // event can retry. This observer never polls or fabricates ON.
                Log.w(TAG, "Official Fusion screen event rejected result=" + result);
            }
        } catch (RuntimeException | LinkageError error) {
            Log.e(TAG, "Cannot forward official Fusion display state", error);
        }
    }

    private static int powerMode(int state) {
        switch (state) {
            case Display.STATE_OFF: return 0;
            case Display.STATE_DOZE: return 1;
            case Display.STATE_ON: return 2;
            case Display.STATE_DOZE_SUSPEND: return 3;
            default: return -1;
        }
    }

    @Override public void onDisplayAdded(int id) {
        if (id == Display.DEFAULT_DISPLAY) updateDefaultDisplay();
    }
    @Override public void onDisplayChanged(int id) {
        if (id == Display.DEFAULT_DISPLAY) updateDefaultDisplay();
    }
    @Override public void onDisplayRemoved(int id) {
        if (id == Display.DEFAULT_DISPLAY) appliedState = -1;
    }

    private static native int nativeScreenState(int panel, int state);
}
