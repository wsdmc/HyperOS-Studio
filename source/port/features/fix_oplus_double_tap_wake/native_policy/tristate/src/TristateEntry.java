package com.android.internal.tristate;

import android.content.Context;
import android.content.Intent;
import android.util.Log;
import java.lang.reflect.Field;
import java.util.List;

/** Adapts the existing Settings header object; its runtime contract is validated at patch time. */
public final class TristateEntry {
    private static void set(Object header, String name, Object value) throws ReflectiveOperationException {
        Field field = header.getClass().getField(name);
        field.set(header, value);
    }
    private static String title(Context context) {
        return context.getResources().getConfiguration().getLocales().get(0).getLanguage().equals("zh") ? "三段键" : "Alert slider";
    }
    @SuppressWarnings({"rawtypes", "unchecked"})
    public static void ensure(Context context, List headers) {
        if (headers == null) return;
        try {
            Class<?> type = Class.forName(TristateEntryContract.HEADER);
            Object found = null;
            int aiId = context.getResources().getIdentifier("ai_key_settings", "id", context.getPackageName());
            for (Object header : headers) {
                if (!type.isInstance(header)) continue;
                long id = type.getField("id").getLong(header);
                Intent intent = (Intent) type.getField("intent").get(header);
                boolean target = intent != null && intent.getComponent() != null
                    && TristateEntryContract.ACTIVITY.equals(intent.getComponent().getClassName());
                if ((aiId != 0 && id == aiId) || target) {
                    if (found != null) throw new IllegalStateException("duplicate slider header");
                    found = header;
                }
            }
            if (found == null) {
                found = type.getConstructor().newInstance();
                set(found, "id", aiId != 0 ? (long) aiId : 0x6f706c7573747269L);
                // Stock filtering has already cached indices for WiFi and selection.
                // Appending a missing entry preserves those existing indices.
                headers.add(found);
            }
            set(found, "titleRes", 0);
            set(found, "title", title(context));
            set(found, "summaryRes", 0);
            set(found, "summary", null);
            set(found, "fragment", null);
            set(found, "intent", new Intent().setClassName("com.miui.securitycore", TristateEntryContract.ACTIVITY));
            int icon = context.getResources().getIdentifier("ic_ai_key_settings", "drawable", context.getPackageName());
            if (icon != 0) set(found, "iconRes", icon);
        } catch (ReflectiveOperationException | RuntimeException error) { Log.e("OplusTristate", "Settings entry failed", error); }
    }
}
