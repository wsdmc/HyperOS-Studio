/*
 * Display adaptation from Maga-King/OP13HyperOSFix, MiChargeHooks.java,
 * SecurityBatteryPage and BatteryPageSample, revision
 * 9e0bb4eafcda3564de815778b55fce6cd99476e8. See THIRD_PARTY_NOTICES.md.
 * Only local read-only display data is used. No health or time estimation.
 */
package org.oneplus13.port.securityui;

import android.content.Context;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.FileReader;
import java.lang.ref.WeakReference;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.util.Locale;
import java.util.Map;
import java.util.WeakHashMap;

public final class BatteryPageDisplay {
    private static final String TEXT_CLASS = "MIO_REVIEW_TEXT_PREFERENCE";
    private static final String BATTERY = "/sys/class/power_supply/battery";
    private static final String OP = "/sys/class/oplus_chg/battery";
    private static final String SUB = "/sys/class/oplus_chg/common/subsystem/battery";
    private static final Map<Object, Page> PAGES = new WeakHashMap<Object, Page>();

    private BatteryPageDisplay() {}

    public static void start(Object fragment) {
        stop(fragment);
        Page page = null;
        try {
            page = new Page(fragment);
            PAGES.put(fragment, page);
            page.start();
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            PAGES.remove(fragment);
            if (page != null) page.stop();
            // The original page still works if its public Preference API changes.
        }
    }

    public static void stop(Object fragment) {
        Page page = PAGES.remove(fragment);
        if (page != null) page.stop();
    }

    private static Object call(Object object, String name, Class<?>[] types,
                               Object... args) throws ReflectiveOperationException {
        Method method = object.getClass().getMethod(name, types);
        return method.invoke(object, args);
    }

    private static Object preference(Object fragment, String key)
            throws ReflectiveOperationException {
        return call(fragment, "findPreference", new Class<?>[]{CharSequence.class}, key);
    }

    private static void text(Object preference, String value) {
        if (preference == null) return;
        try {
            call(preference, "setText", new Class<?>[]{String.class}, value);
        } catch (ReflectiveOperationException | RuntimeException ignored) {}
    }

    private static void neutralize(Object preference) {
        if (preference == null) return;
        try {
            call(preference, "setIntent", new Class<?>[]{android.content.Intent.class}, (Object) null);
            call(preference, "setSelectable", new Class<?>[]{boolean.class}, false);
            call(preference, "setClickable", new Class<?>[]{boolean.class}, false);
            call(preference, "setTouchAnimationEnable", new Class<?>[]{boolean.class}, false);
        } catch (ReflectiveOperationException | RuntimeException ignored) {}
    }

    private static final class Page implements Runnable {
        private final WeakReference<Object> fragment;
        private final Handler main = new Handler(Looper.getMainLooper());
        private final Object category;
        private final Context context;
        private final Constructor<?> constructor;
        private final Method add;
        private final Object temperature, cycle, production, firstUse;
        private final Object design, full, power, voltage, current, remaining;
        private HandlerThread thread;
        private Handler worker;
        private volatile boolean running;

        Page(Object fragment) throws ReflectiveOperationException {
            this.fragment = new WeakReference<Object>(fragment);
            this.context = (Context) call(fragment, "getContext", new Class<?>[0]);
            this.category = preference(fragment, "preference_key_category_battery_info");
            if (context == null || category == null) throw new IllegalStateException("Page detached");
            Class<?> type = Class.forName(TEXT_CLASS, false, fragment.getClass().getClassLoader());
            this.constructor = type.getConstructor(Context.class);
            Method addMethod = null;
            for (Method candidate : category.getClass().getMethods()) {
                if (candidate.getName().equals("addPreference")
                        && candidate.getParameterTypes().length == 1
                        && candidate.getParameterTypes()[0].isAssignableFrom(type)) {
                    if (addMethod != null) throw new IllegalStateException("Ambiguous Preference API");
                    addMethod = candidate;
                }
            }
            if (addMethod == null) throw new NoSuchMethodException("addPreference");
            this.add = addMethod;
            neutralize(preference(fragment, "reference_battery_health"));
            neutralize(preference(fragment, "reference_toady_charge_time"));
            temperature = ensure("reference_current_temp", "电池温度", 900);
            cycle = ensure("reference_cycle_count", "电池循环次数", 901);
            production = ensure("reference_production_date", "电池生产日期", 902);
            firstUse = ensure("reference_first_use_date", "首次使用日期", 903);
            design = ensure("mio_battery_design_capacity", "电池设计容量", 904);
            full = ensure("mio_battery_full_capacity", "电池充满容量", 905);
            power = ensure("mio_current_battery_power", "电池功率（当前功耗）", 906);
            voltage = ensure("mio_voltage_shutdown", "当前电压 / 关机电压", 907);
            current = ensure("mio_battery_current", "当前电流", 908);
            remaining = ensure("mio_battery_remaining", "当前容量", 909);
        }

        private Object ensure(String key, String title, int order)
                throws ReflectiveOperationException {
            Object owner = fragment.get();
            if (owner == null) throw new IllegalStateException("Page detached");
            Object row = preference(owner, key);
            if (row == null) {
                row = constructor.newInstance(context);
                call(row, "setKey", new Class<?>[]{String.class}, key);
                call(row, "setOrder", new Class<?>[]{int.class}, order);
                Object added = add.invoke(category, row);
                if (Boolean.FALSE.equals(added)) throw new IllegalStateException("Row not added");
            }
            call(row, "setTitle", new Class<?>[]{CharSequence.class}, title);
            neutralize(row);
            text(row, "--");
            return row;
        }

        void start() {
            running = true;
            thread = new HandlerThread("MioBatteryDisplay");
            thread.start();
            worker = new Handler(thread.getLooper());
            worker.post(this);
        }

        void stop() {
            running = false;
            main.removeCallbacksAndMessages(null);
            if (worker != null) worker.removeCallbacksAndMessages(null);
            if (thread != null) thread.quitSafely();
            worker = null;
            thread = null;
        }

        @Override public void run() {
            if (!running) return;
            final Sample sample;
            try {
                sample = Sample.read();
            } catch (RuntimeException ignored) {
                stop();
                return;
            }
            main.post(new Runnable() {
                @Override public void run() { if (running) render(sample); }
            });
            Handler handler = worker;
            if (running && handler != null) handler.postDelayed(this, 1000L);
        }

        private void render(Sample s) {
            text(temperature, s.temperature == null ? "--"
                    : String.format(Locale.getDefault(), "%.1f ℃", s.temperature / 10.0));
            text(cycle, units(s.cycles, " 次"));
            optional(production, s.production);
            optional(firstUse, s.firstUse);
            text(design, units(s.design, " mAh"));
            text(full, units(s.full, " mAh"));
            text(power, s.power == null ? "--"
                    : String.format(Locale.getDefault(), "%+.2f W", s.power));
            text(voltage, units(s.voltage, "") + " / " + units(s.shutdown, "") + " mV");
            text(current, s.current == null ? "--"
                    : String.format(Locale.getDefault(), "%+d mA", s.current));
            text(remaining, units(s.remaining, " mAh"));
        }

        private static void optional(Object row, String value) {
            try { call(row, "setVisible", new Class<?>[]{boolean.class}, value != null); }
            catch (ReflectiveOperationException | RuntimeException ignored) {}
            if (value != null) text(row, value);
        }
    }

    private static String units(Long value, String unit) {
        return value == null ? "--" : value + unit;
    }

    private static Long number(String... paths) {
        for (String path : paths) {
            String value = read(path);
            if (value == null) continue;
            try { return Long.valueOf(value.trim()); }
            catch (NumberFormatException ignored) {}
        }
        return null;
    }

    private static String read(String path) {
        try (BufferedReader reader = new BufferedReader(new FileReader(path))) {
            return reader.readLine();
        } catch (java.io.IOException | SecurityException ignored) { return null; }
    }

    private static Long positive(Long value) { return value != null && value > 0 ? value : null; }
    private static Long microToMilli(Long value) {
        // power_supply class quantities have fixed micro-units, including low
        // and zero values. Oplus vendor nodes are handled separately.
        return value == null ? null : value / 1000;
    }
    private static Long parse(String value) {
        try { return Long.valueOf(value.trim()); } catch (NumberFormatException ignored) { return null; }
    }
    private static String date(String... paths) {
        for (String path : paths) {
            String value = read(path);
            if (value == null) continue;
            value = value.trim();
            String digits = value.replace("-", "");
            if (digits.matches("[0-9]{8}") && !digits.equals("99999999")
                    && !digits.equals("00000000") && Integer.parseInt(digits.substring(0, 4)) >= 2000)
                return value;
        }
        return null;
    }

    private static final class Sample {
        Long temperature, cycles, design, full, voltage, shutdown, current, remaining;
        String production, firstUse;
        Double power;

        static Sample read() {
            return read(BATTERY, OP, SUB);
        }

        // Separate roots let the host tests exercise the actual file reader,
        // units, malformed data and fallback order without touching sysfs.
        private static Sample read(String battery, String op, String sub) {
            Sample s = new Sample();
            s.temperature = number(battery + "/temp");
            s.cycles = number(battery + "/device/battery/cycle_count", op + "/battery_cc");
            if (s.cycles != null && s.cycles < 0) s.cycles = null;
            s.design = positive(number(sub + "/design_capacity", op + "/design_capacity"));
            s.full = positive(number(sub + "/battery_fcc", op + "/battery_fcc"));
            s.shutdown = positive(number(sub + "/vbat_uv", op + "/vbat_uv"));
            s.production = date(sub + "/battery_manu_date", op + "/battery_manu_date");
            s.firstUse = date(sub + "/battery_first_usage_date", op + "/battery_first_usage_date");
            Long cell1 = null, cell2 = null;
            // Both reviewed Oplus roots expose the same BCC layout/units.
            // Fill missing/invalid fields from SUB; a nonempty malformed OP
            // read must not suppress a usable lower-priority sample.
            for (String root : new String[]{op, sub}) {
                String bcc = BatteryPageDisplay.read(root + "/bcc_parms");
                if (bcc == null) continue;
                String[] values = bcc.split(",", -1);
                if (values.length <= 11) continue;
                if (cell1 == null) cell1 = positive(parse(values[6]));
                if (cell2 == null) cell2 = positive(parse(values[11]));
                if (s.current == null) {
                    Long raw = parse(values[8]);
                    if (raw != null) s.current = -raw;
                }
                if (cell1 != null && cell2 != null && s.current != null) break;
            }
            if (s.current == null) {
                // Explicit OP13 ColorOS17 node contract:
                // oplus-ma-discharge-positive-v1. Health's API adapter multiplies
                // by -1000 without changing this raw mA/discharge-positive node.
                // Keep the BCC and fallback display convention charge-positive.
                Long raw = number(battery + "/current_now");
                if (raw != null) s.current = -raw;
            }
            if (cell1 != null && cell2 != null) {
                s.voltage = (cell1 + cell2) / 2;
                if (s.current != null) s.power = (cell1 + cell2) * (double) s.current / 1000000.0;
            } else {
                s.voltage = positive(microToMilli(number(battery + "/voltage_now")));
                // A single voltage node does not establish pack topology.
                // Power remains unavailable without both reviewed BCC cells.
            }
            s.remaining = microToMilli(number(battery + "/charge_now"));
            if (s.remaining != null && s.remaining < 0) s.remaining = null;
            if (s.remaining == null) s.remaining = number(sub + "/battery_rm", op + "/battery_rm");
            if (s.remaining != null && s.remaining < 0) s.remaining = null;
            return s;
        }
    }
}
