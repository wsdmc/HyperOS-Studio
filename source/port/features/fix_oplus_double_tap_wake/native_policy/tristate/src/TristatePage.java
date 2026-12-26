package com.android.settings.tristate;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.ContentResolver;
import android.content.Context;
import android.provider.Settings;
import android.util.AttributeSet;
import android.util.Log;
import android.widget.Toast;
import com.android.internal.tristate.TristateConfig;
import java.lang.ref.WeakReference;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.WeakHashMap;

/** Uses the ROM's existing MIUIX PreferenceFragment, theme and drop-down picker. */
public final class TristatePage {
    private static final String TAG = "OplusTristate";
    private static final WeakHashMap<Object, WeakReference<TristatePage>> PAGES = new WeakHashMap<>();
    private final Activity activity;
    private final Context themedContext;
    private final Class<?> preferenceType;
    private final Class<?> dropDownType;
    private final Object screen;
    private final Object[] positions = new Object[3];
    private final String[] labels;

    private TristatePage(Object fragment) throws ReflectiveOperationException {
        activity = (Activity) call(fragment, "getActivity");
        if (activity == null) throw new IllegalStateException("Fragment is not attached");
        // Inflate the current ROM's original resource to retain its themed manager
        // and screen. Only the original AI-key preference rows are replaced.
        call(fragment, "addPreferencesFromResource", new Class<?>[]{int.class}, TristateUiContract.XML);
        screen = call(fragment, "getPreferenceScreen");
        themedContext = (Context) call(screen, "getContext");
        ClassLoader loader = activity.getClassLoader();
        preferenceType = Class.forName(TristateUiContract.PREFERENCE, true, loader);
        dropDownType = Class.forName(TristateUiContract.DROPDOWN, true, loader);
        labels = activity.getResources().getConfiguration().getLocales().get(0).getLanguage().equals("zh")
                ? TristateConfig.CHINESE : TristateConfig.ENGLISH;
    }

    /** Called instead of the stock AI-key Fragment's onCreatePreferences body. */
    public static void show(Object fragment) {
        try {
            TristatePage page = new TristatePage(fragment);
            page.create();
            PAGES.put(fragment, new WeakReference<>(page));
        } catch (ReflectiveOperationException | RuntimeException error) {
            Log.e(TAG, "Official preference page could not be created", error);
        }
    }

    /** Called after the stock Fragment superclass has resumed. */
    public static void refresh(Object fragment) {
        WeakReference<TristatePage> reference = PAGES.get(fragment);
        TristatePage page = reference == null ? null : reference.get();
        if (page == null) return;
        try { page.updateValues(); }
        catch (ReflectiveOperationException | RuntimeException error) {
            Log.e(TAG, "Official preference values could not be refreshed", error);
        }
    }

    private String text(String chinese, String english) {
        return labels == TristateConfig.CHINESE ? chinese : english;
    }

    private ContentResolver resolver() { return activity.getContentResolver(); }

    private void create() throws ReflectiveOperationException {
        call(screen, TristateUiContract.REMOVE_ALL);
        String title = text("三段键", "Alert slider");
        activity.setTitle(title);
        activity.setTaskDescription(new ActivityManager.TaskDescription(title));
        call(screen, "setTitle", new Class<?>[]{CharSequence.class}, title);
        String[] titles = {text("上档", "Upper position"), text("中档", "Middle position"), text("下档", "Lower position")};
        for (int i = 0; i < positions.length; i++) {
            final int index = i;
            Object preference = dropDownType.getConstructor(Context.class).newInstance(themedContext);
            positions[i] = preference;
            configure(preference, TristateConfig.KEYS[i], titles[i], i);
            call(preference, TristateUiContract.SET_ENTRIES, new Class<?>[]{CharSequence[].class}, (Object) labels);
            call(preference, TristateUiContract.SET_VALUES, new Class<?>[]{CharSequence[].class}, (Object) TristateConfig.ACTIONS);
            listen(preference, "setOnPreferenceChangeListener", (proxy, method, arguments) -> {
                if (method.getDeclaringClass() == Object.class) return objectMethod(proxy, method, arguments);
                String action = String.valueOf(arguments[1]);
                if (!action.equals(TristateConfig.value(action, index + 1))) return false;
                boolean saved = Settings.Secure.putString(resolver(), TristateConfig.KEYS[index], action);
                if (!saved) failed();
                return saved;
            });
            add(preference);
        }
        Object reset = preferenceType.getConstructor(Context.class, AttributeSet.class).newInstance(themedContext, null);
        configure(reset, "tristate_reset", text("恢复默认", "Reset to defaults"), 3);
        listen(reset, "setOnPreferenceClickListener", (proxy, method, arguments) -> {
            if (method.getDeclaringClass() == Object.class) return objectMethod(proxy, method, arguments);
            boolean saved = true;
            for (int i = 0; i < positions.length; i++) {
                saved &= Settings.Secure.putString(resolver(), TristateConfig.KEYS[i], TristateConfig.DEFAULTS[i]);
            }
            if (!saved) failed();
            updateValues();
            return true;
        });
        add(reset);
        updateValues();
    }

    private void configure(Object preference, String key, String title, int order) throws ReflectiveOperationException {
        call(preference, "setKey", new Class<?>[]{String.class}, key);
        call(preference, "setTitle", new Class<?>[]{CharSequence.class}, title);
        call(preference, "setOrder", new Class<?>[]{int.class}, order);
        call(preference, "setPersistent", new Class<?>[]{boolean.class}, false);
        call(preference, "setIconSpaceReserved", new Class<?>[]{boolean.class}, false);
    }

    private void add(Object preference) throws ReflectiveOperationException {
        call(screen, TristateUiContract.ADD, new Class<?>[]{preferenceType}, preference);
    }

    private void updateValues() throws ReflectiveOperationException {
        for (int i = 0; i < positions.length; i++) {
            String value = TristateConfig.value(Settings.Secure.getString(resolver(), TristateConfig.KEYS[i]), i + 1);
            call(positions[i], TristateUiContract.SET_VALUE, new Class<?>[]{String.class}, value);
        }
    }

    private void failed() {
        Toast.makeText(activity, text("保存失败，请重试", "Could not save. Please try again."), Toast.LENGTH_SHORT).show();
    }

    private static void listen(Object preference, String setter, InvocationHandler listener) throws ReflectiveOperationException {
        Method match = null;
        for (Method method : preference.getClass().getMethods()) {
            if (method.getName().equals(setter) && method.getParameterTypes().length == 1) {
                if (match != null) throw new IllegalStateException("Ambiguous preference listener: " + setter);
                match = method;
            }
        }
        if (match == null) throw new NoSuchMethodException(setter);
        Class<?> listenerType = match.getParameterTypes()[0];
        Object proxy = Proxy.newProxyInstance(listenerType.getClassLoader(), new Class<?>[]{listenerType}, listener);
        match.invoke(preference, proxy);
    }

    private static Object objectMethod(Object proxy, Method method, Object[] arguments) {
        if ("equals".equals(method.getName())) return proxy == arguments[0];
        if ("hashCode".equals(method.getName())) return System.identityHashCode(proxy);
        return "TristatePreferenceListener";
    }

    private static Object call(Object target, String method) throws ReflectiveOperationException {
        return call(target, method, new Class<?>[0]);
    }

    private static Object call(Object target, String method, Class<?>[] types, Object... arguments) throws ReflectiveOperationException {
        return target.getClass().getMethod(method, types).invoke(target, arguments);
    }
}
