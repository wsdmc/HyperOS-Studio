package com.android.romcompat;

import android.app.Notification;
import android.app.NotificationChannel;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.UserHandle;
import android.service.notification.NotificationListenerService.Ranking;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/** Opens the channel from the existing More menu; leaves stock policy intact. */
public final class SystemUiNotificationSettings {
    private static final String CHANNEL_FRAGMENT =
            "com.android.settings.notification.ChannelNotificationSettings";
    private SystemUiNotificationSettings() {}

    private static Object field(Object owner, String name) throws Exception {
        if (owner == null) return null;
        for (Class<?> type = owner.getClass(); type != null; type = type.getSuperclass()) {
            try {
                Field f = type.getDeclaredField(name);
                f.setAccessible(true);
                return f.get(owner);
            } catch (NoSuchFieldException ignored) { }
        }
        throw new NoSuchFieldException(name);
    }

    private static Object call(Object owner, String name) throws Exception {
        Method method = owner.getClass().getMethod(name);
        method.setAccessible(true);
        return method.invoke(owner);
    }

    /** False asks the original listener to run its unmodified app-settings path. */
    public static boolean open(Object row, Context userContext, String packageName,
                               int uid, String postedChannelId) {
        if (row == null || userContext == null || packageName == null
                || packageName.isEmpty() || uid < 0) return false;
        try {
            Object sbnObject = field(row, "mSbn");
            if (!(sbnObject instanceof StatusBarNotification)) return false;
            StatusBarNotification sbn = (StatusBarNotification) sbnObject;
            Class<?> utility = Class.forName(
                    "com.miui.systemui.notification.MiuiBaseNotifUtil", false,
                    row.getClass().getClassLoader());
            if (Boolean.TRUE.equals(utility.getMethod("isHybrid", StatusBarNotification.class)
                    .invoke(null, sbn))) return false;

            String channelId = postedChannelId;
            Object parent = field(row, "mParent");
            Object entry = parent == null ? null : call(parent, "getEntry");
            Object ranking = entry == null ? null : field(entry, "mRanking");
            if (ranking instanceof Ranking) {
                NotificationChannel channel = ((Ranking) ranking).getChannel();
                if (channel != null) channelId = channel.getId();
            }
            Notification notification = sbn.getNotification();
            if (channelId == null && notification != null) {
                channelId = notification.getChannelId();
            }
            // Retain the stock target-channel mapping for Xiaomi push proxies.
            if ("com.miui.systemAdSolution".equals(call(sbn, "getOpPkg"))
                    && notification != null && notification.extras != null) {
                channelId = notification.extras.getString("xmsf_msa_channel_id", channelId);
            }
            if (channelId == null || channelId.isEmpty() || "null".equals(channelId)
                    || "miscellaneous".equals(channelId)) return false;

            Bundle args = new Bundle();
            args.putString("android.provider.extra.CHANNEL_ID", channelId);
            args.putString("android.provider.extra.APP_PACKAGE", packageName);
            args.putString("package", packageName);
            args.putString("packageName", packageName);
            args.putString("miui.targetPkg", packageName);
            args.putInt("uid", uid);
            Intent intent = new Intent(Intent.ACTION_MAIN)
                    .setClassName("com.android.settings", "com.android.settings.SubSettings")
                    .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK | Intent.FLAG_ACTIVITY_NEW_TASK)
                    .putExtra(":android:show_fragment", CHANNEL_FRAGMENT)
                    .putExtra(":settings:show_fragment", CHANNEL_FRAGMENT)
                    .putExtra(":android:show_fragment_args", args)
                    .putExtra(":settings:show_fragment_args", args);
            // Same current-user semantics as the original SystemUI listener.
            UserHandle current = (UserHandle) UserHandle.class.getField("CURRENT").get(null);
            Context.class.getMethod("startActivityAsUser", Intent.class, UserHandle.class)
                    .invoke(userContext, intent, current);
            return true;
        } catch (Exception error) {
            Log.w("RomNotifications", "Channel shortcut unavailable; using app settings", error);
            return false;
        }
    }
}
