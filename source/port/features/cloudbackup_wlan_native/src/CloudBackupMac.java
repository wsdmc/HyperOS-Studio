package com.android.romcompat;
import android.app.Application;
import android.content.Context;
import android.net.wifi.WifiManager;
import java.util.Locale;
public final class CloudBackupMac {
    private static boolean valid(String mac){
        return mac!=null&&mac.matches("(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}")&&
            !mac.equalsIgnoreCase("02:00:00:00:00:00")&&!mac.equalsIgnoreCase("00:00:00:00:00:00")&&!mac.equalsIgnoreCase("ff:ff:ff:ff:ff:ff");
    }
    public static String factoryAddress(){
        try {
            Application app=(Application)Class.forName("android.app.ActivityThread").getMethod("currentApplication").invoke(null);
            if(app==null)return null;
            WifiManager wifi=(WifiManager)app.getSystemService(Context.WIFI_SERVICE);
            String[] addresses=(String[])WifiManager.class.getMethod("getFactoryMacAddresses").invoke(wifi);
            if(addresses!=null)for(String mac:addresses)if(valid(mac))return mac.toLowerCase(Locale.ROOT);
        }catch(Exception ignored){}
        return null;
    }
}
