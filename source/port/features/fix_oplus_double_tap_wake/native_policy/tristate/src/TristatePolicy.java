package com.android.internal.tristate;

import android.app.KeyguardManager;
import android.content.*;
import android.database.ContentObserver;
import android.hardware.input.InputManager;
import android.media.AudioManager;
import android.os.*;
import android.provider.Settings;
import android.util.Log;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.widget.Toast;
import java.io.BufferedReader;
import java.io.FileReader;
import java.lang.reflect.Field;
import java.util.Collections;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/** Runs in the existing input policy; no daemon, polling loop, root or module dependency. */
public final class TristatePolicy {
    private static final String TAG = "OplusTristate";
    private static volatile TristatePolicy instance;
    private final Context context;
    private final Handler handler;
    private final AudioManager audio;
    private final PowerManager power;
    private final KeyguardManager keyguard;
    private final InputManager inputs;
    private final ConcurrentHashMap<Integer, String> sliderDevices = new ConcurrentHashMap<>();
    private volatile Set<Integer> groupedSliderDevices = Collections.emptySet();
    private int lastPosition = -1;
    private int generation;
    private int user;
    private Sample pendingSample;

    public static synchronized void initialize(Object policy) {
        if (instance != null) return;
        try {
            Context context = null;
            for (Class<?> type = policy.getClass(); type != null; type = type.getSuperclass()) {
                try {
                    Field f = type.getDeclaredField(TristateHardware.CONTEXT_FIELD);
                    f.setAccessible(true);
                    context = (Context) f.get(policy);
                    break;
                } catch (NoSuchFieldException ignored) { }
            }
            if (context == null) throw new IllegalStateException("policy context unavailable");
            instance = new TristatePolicy(context);
            instance.handler.post(instance::start);
            Log.i(TAG, "initialized: input=" + TristateHardware.INPUT + " scan=" + TristateHardware.SCAN);
        } catch (ReflectiveOperationException | RuntimeException error) {
            Log.e(TAG, "initialization failed", error);
        }
    }

    private TristatePolicy(Context context) {
        this.context = context;
        HandlerThread worker = new HandlerThread(TAG, android.os.Process.THREAD_PRIORITY_BACKGROUND);
        worker.start();
        handler = new Handler(worker.getLooper());
        audio = context.getSystemService(AudioManager.class);
        power = context.getSystemService(PowerManager.class);
        keyguard = context.getSystemService(KeyguardManager.class);
        inputs = context.getSystemService(InputManager.class);
    }

    private void start() {
        // Device IDs, like eventN, may change at boot or hotplug. Refresh only on
        // InputManager's device notifications; there is no periodic scan or poll.
        if (inputs != null) {
            try {
                inputs.registerInputDeviceListener(new InputManager.InputDeviceListener() {
                    @Override public void onInputDeviceAdded(int id) { updateDevice(id); updateGroups(); }
                    @Override public void onInputDeviceChanged(int id) { updateDevice(id); updateGroups(); }
                    @Override public void onInputDeviceRemoved(int id) { sliderDevices.remove(id); updateGroups(); }
                }, handler);
                for (int id : inputs.getInputDeviceIds()) updateDevice(id);
                updateGroups();
            } catch (RuntimeException error) {
                // Live KeyEvent device resolution still works without this cache.
                Log.w(TAG, "input device observation unavailable", error);
            }
        }
        ContentObserver observer = new ContentObserver(handler) {
            @Override public void onChange(boolean self) { refresh(); }
        };
        try {
            for (String key : TristateConfig.KEYS) {
                ContentResolver.class.getMethod("registerContentObserver", android.net.Uri.class,
                    boolean.class, ContentObserver.class, int.class).invoke(context.getContentResolver(),
                    Settings.Secure.getUriFor(key), false, observer, -1);
            }
        } catch (ReflectiveOperationException | RuntimeException error) {
            // Configuration observation failure must not disable physical input.
            Log.e(TAG, "per-user settings observer unavailable", error);
        }
        IntentFilter filter = new IntentFilter();
        filter.addAction(Intent.ACTION_BOOT_COMPLETED);
        filter.addAction("android.intent.action.USER_SWITCHED");
        filter.addAction(Intent.ACTION_USER_UNLOCKED);
        try {
            context.registerReceiver(new BroadcastReceiver() {
                @Override public void onReceive(Context unused, Intent intent) { refresh(); }
            }, filter, null, handler, Context.RECEIVER_NOT_EXPORTED);
        } catch (RuntimeException error) { Log.e(TAG, "lifecycle receiver unavailable", error); }
        refresh();
    }

    private void updateDevice(int id) {
        try {
            InputDevice device = inputs.getInputDevice(id);
            if (device != null && TristateInput.matchesName(device.getName(), TristateHardware.INPUT)) {
                String previous = sliderDevices.put(id, device.getName());
                if (!device.getName().equals(previous)) Log.i(TAG, "input found: id=" + id + " name=" + device.getName());
            } else {
                sliderDevices.remove(id);
            }
        } catch (RuntimeException error) {
            sliderDevices.remove(id);
            Log.w(TAG, "input device unavailable: id=" + id, error);
        }
    }

    private boolean isSlider(KeyEvent event) {
        if (event.getScanCode() != TristateHardware.SCAN || event.getDeviceId() < 0) return false;
        InputDevice device = event.getDevice();
        if (device != null) {
            if (!TristateInput.matchesName(device.getName(), TristateHardware.INPUT)) {
                sliderDevices.remove(event.getDeviceId());
                return groupedSliderDevices.contains(event.getDeviceId());
            }
            sliderDevices.put(event.getDeviceId(), device.getName());
            return true;
        }
        // Some ROM callbacks temporarily cannot resolve InputDevice. Only use an
        // ID verified by its name; an ordinary keyboard F3 must remain untouched.
        return sliderDevices.containsKey(event.getDeviceId())
                || groupedSliderDevices.contains(event.getDeviceId());
    }

    private void updateGroups() {
        try {
            Set<Integer> verified = TristateInputGroups.discover(TristateHardware.INPUT);
            if (!verified.equals(groupedSliderDevices)) {
                Log.i(TAG, "verified slider groups: " + verified);
            }
            groupedSliderDevices = verified;
        } catch (ReflectiveOperationException | RuntimeException error) {
            groupedSliderDevices = Collections.emptySet();
            Log.w(TAG, "input group observation unavailable", error);
        }
    }

    public static boolean intercept(KeyEvent event) {
        TristatePolicy state = instance;
        if (state == null || event == null) return false;
        if (!state.isSlider(event)) return false;
        if (event.getAction() == KeyEvent.ACTION_DOWN && event.getRepeatCount() == 0) {
            Log.i(TAG, "input accepted: id=" + event.getDeviceId() + " scan=" + event.getScanCode());
            Sample sample = state.new Sample();
            // Cover deferred proc publication without turning on the display.
            // Each sample releases its own lock immediately on completion/cancel.
            sample.wake.acquire(1000);
            if (!state.handler.post(() -> state.beginSample(sample))) sample.close();
        }
        return true; // Consume both halves, including a configured "none".
    }

    private void beginSample(Sample sample) {
        generation++;
        if (pendingSample != null) pendingSample.close();
        pendingSample = sample;
        sample.expected = generation;
        handler.postDelayed(sample, 8);
    }

    private final class Sample implements Runnable {
        final PowerManager.WakeLock wake = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, TAG + ":input");
        int expected;
        int attempt;
        @Override public void run() { sample(this); }
        void close() {
            handler.removeCallbacks(this);
            if (wake.isHeld()) wake.release();
            if (pendingSample == this) pendingSample = null;
        }
    }

    private static int currentUser() throws ReflectiveOperationException {
        return (Integer) Class.forName("android.app.ActivityManager").getMethod("getCurrentUser").invoke(null);
    }
    private int readPosition() {
        try (BufferedReader reader = new BufferedReader(new FileReader(TristateHardware.PATH))) {
            return TristateInput.position(reader.readLine());
        } catch (Exception error) {
            Log.w(TAG, "position unavailable: " + error.getClass().getSimpleName());
            return -1;
        }
    }
    private String action(int position) throws ReflectiveOperationException {
        String raw = (String) Settings.Secure.class.getMethod("getStringForUser", ContentResolver.class,
            String.class, int.class).invoke(null, context.getContentResolver(), TristateConfig.KEYS[position - 1], user);
        return TristateConfig.value(raw, position);
    }

    private void refresh() {
        generation++;
        if (pendingSample != null) pendingSample.close();
        restore(generation, 0);
    }

    private void restore(int expected, int attempt) {
        if (expected != generation) return;
        try {
            user = currentUser();
            int position = readPosition();
            if (position < 0) {
                if (attempt < 4) handler.postDelayed(() -> restore(expected, attempt + 1), 1000);
                return;
            }
            lastPosition = position;
            // Boot, switch-user and editing the active slot only reapply fixed state actions.
            String action = action(position);
            if (setRinger(action)) Log.i(TAG, "restored user=" + user + " position=" + position + " action=" + action);
        } catch (Exception error) { Log.e(TAG, "configuration restore failed", error); }
    }

    private void sample(Sample sample) {
        if (sample.expected != generation) { sample.close(); return; }
        boolean retry = false;
        try {
            int foreground = currentUser();
            if (foreground != user) { refresh(); return; }
            int position = readPosition();
            // Driver event may arrive before proc publication; retry a bounded 3 times.
            if (position < 0 || position == lastPosition) {
                if (sample.attempt < 3) {
                    sample.attempt++;
                    retry = handler.postDelayed(sample, 20);
                } else {
                    Log.i(TAG, "input settled without a new position: position=" + position
                            + " previous=" + lastPosition);
                }
                return;
            }
            lastPosition = position;
            String action = action(position);
            if ("none".equals(action)) return;
            long token = Binder.clearCallingIdentity();
            PowerManager.WakeLock lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, TAG + ":action");
            try {
                lock.acquire(3000);
                if (setRinger(action)) {
                    Log.i(TAG, "position=" + position + " action=" + action + " accepted=true");
                    return;
                }
                // Preserve lockscreen privacy: a slider must not capture the screen or start recording while locked.
                if (TristateConfig.requiresUnlock(action)
                        && (!power.isInteractive() || keyguard.isKeyguardLocked())) {
                    Log.i(TAG, "action requires unlocked screen: " + action);
                    return;
                }
                Bundle extras = new Bundle();
                extras.putBoolean("disable_shortcut_track", true);
                extras.putInt("position", position);
                extras.putInt("user", user);
                extras.putString("gesture", "0");
                String source = "launch_ai_memory".equals(action) ? "click_mi_ai_key" : "long_press_mi_ai_key";
                boolean accepted = TristateActions.execute(context, action, source, extras);
                Log.i(TAG, "position=" + position + " action=" + action + " accepted=" + accepted);
                if (!accepted) Toast.makeText(context, "三段键：当前功能不可用", Toast.LENGTH_SHORT).show();
            } finally {
                if (lock.isHeld()) lock.release();
                Binder.restoreCallingIdentity(token);
            }
        } catch (Exception error) { Log.e(TAG, "action failed", error); }
        finally { if (!retry) sample.close(); }
    }

    private boolean setRinger(String action) throws ReflectiveOperationException {
        int mode = TristateConfig.ringer(action);
        if (mode < 0) return false;
        AudioManager.class.getMethod("setRingerModeInternal", int.class).invoke(audio, mode);
        return true;
    }
}
