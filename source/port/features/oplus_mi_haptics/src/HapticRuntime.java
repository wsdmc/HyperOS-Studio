package com.android.romcompat;

import android.content.Context;
import android.os.Handler;
import android.os.SystemClock;
import android.os.VibrationAttributes;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.Settings;
import java.lang.reflect.Field;

/** Scene selection and continuous gain; transport remains in the original HAL. */
public final class HapticRuntime {
    private static long lastFingerprint;
    private HapticRuntime() {}

    public static float feedbackScale(Context context) {
        float value = 1.0f;
        float maximum = 1.5f;
        try {
            String version = (String) Class.forName("android.os.SystemProperties")
                    .getMethod("get", String.class, String.class)
                    .invoke(null, "sys.haptic.slide_version", "");
            if ("2.0".equals(version)) maximum = 1.0f;
            value = ((Number) Settings.System.class
                    .getMethod("getFloatForUser", android.content.ContentResolver.class,
                            String.class, float.class, int.class)
                    .invoke(null, context.getContentResolver(),
                            "haptic_feedback_infinite_intensity", maximum, -2)).floatValue();
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            value = maximum;
        }
        if (Float.isNaN(value) || Float.isInfinite(value)) value = maximum;
        value = Math.max(0f, Math.min(1f, value / maximum));
        return 1f / 3f + (1.30f - 1f / 3f) * value;
    }

    private static boolean enabled(Context context) {
        return context != null
                && Settings.System.getInt(context.getContentResolver(),
                        "haptic_feedback_enabled", 1) != 0
                && Settings.System.getInt(context.getContentResolver(),
                        "haptic_feedback_disable", 0) == 0
                && Settings.System.getInt(context.getContentResolver(), "vibrate_on", 1) != 0;
    }

    public static void play(Context context, int id, int strength) {
        if (!enabled(context)) return;
        Vibrator vibrator = context.getSystemService(Vibrator.class);
        if (vibrator == null) return;
        try {
            VibrationEffect effect = VibrationEffect.createPredefined(id);
            effect = (VibrationEffect) effect.getClass()
                    .getMethod("applyEffectStrength", int.class).invoke(effect, strength);
            vibrator.vibrate(effect,
                    new VibrationAttributes.Builder().setUsage(VibrationAttributes.USAGE_TOUCH).build());
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            // Do not fall back to a long one-shot for an unavailable calibrated effect.
        }
    }

    private static Object field(Object target, String name) throws ReflectiveOperationException {
        Field field = target.getClass().getDeclaredField(name);
        field.setAccessible(true);
        return field.get(target);
    }

    private static void post(Context context, Handler handler, int id, int strength) {
        Runnable action = () -> play(context, id, strength);
        if (handler == null || handler.getLooper().isCurrentThread()) action.run();
        else handler.post(action);
    }

    private static synchronized boolean fingerprintEdge() {
        long now = SystemClock.elapsedRealtime();
        if (now - lastFingerprint < 350L) return false;
        lastFingerprint = now;
        return true;
    }

    /** Exact aliases from OP13HyperOSFix 1.58; leave all other scenes unchanged. */
    public static boolean scene(Object controller, int primary, int fallback,
                                String key, Handler handler) {
        int id, strength = 2;
        boolean fingerprint = false;
        if (primary == 1 && fallback == -1 && "long_press".equals(key)) id = 5;
        else if (primary == 212 && fallback == 93) { id = 10; strength = 0; }
        else if (primary == 210 || (primary == -1 && fallback == 166)) {
            id = 5; fingerprint = true;
        } else if (primary == 207 && fallback == 165) id = 12;
        else return false;
        try {
            Context context = (Context) field(field(controller, "mHapticFeedbackUtil"), "mContext");
            if (fingerprint && !fingerprintEdge()) return true;
            if (primary == 1) {
                float normal = (feedbackScale(context) - 1f / 3f) / (1.30f - 1f / 3f);
                strength = normal >= .67f ? 2 : normal >= .34f ? 1 : 0;
            }
            post(context, handler, id, strength);
            return true;
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            return false;
        }
    }

    public static void fingerprintAuthenticated(Object manager, int command) {
        if (command != 103) return;
        try {
            int mode = ((Number) field(manager, "mGxzwUnlockMode")).intValue();
            if (mode != 1 && mode != 2) return;
            Context context = (Context) field(manager, "mContext");
            Handler handler = (Handler) field(manager, "mHandler");
            if (fingerprintEdge()) post(context, handler, 5, 2);
        } catch (ReflectiveOperationException | RuntimeException ignored) {}
    }
}
