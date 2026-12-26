package local.mio.walletnative;

import android.app.Activity;
import android.app.Application;
import android.app.KeyguardManager;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.nfc.cardemulation.CardEmulation;
import android.os.SystemClock;
import android.provider.Settings;
import java.lang.reflect.Field;
import java.util.Map;
import java.util.Locale;

/** App-local compatibility; never changes global identity, keys, or eSE data. */
public final class WalletCompat {
    public static String buildBRAND() { return WalletIdentity.PROPERTIES.get("ro.product.brand"); }
    public static String buildMANUFACTURER() { return WalletIdentity.PROPERTIES.get("ro.product.manufacturer"); }
    public static String buildMODEL() { return WalletIdentity.PROPERTIES.get("ro.product.model"); }
    public static String buildPRODUCT() { return WalletIdentity.PROPERTIES.get("ro.product.name"); }
    public static String buildDEVICE() { return WalletIdentity.PROPERTIES.get("ro.product.device"); }
    private static volatile Context context;
    private static volatile long lockedUntil;
    private static final String MARKER="local.mio.coloroswalletcompat.extra.LOCKSCREEN_SESSION";
    public static void attach(Context value) {
        context=value.getApplicationContext(); if(context==null)context=value;
        exposeLspFramework(value.getClassLoader());
    }
    private static boolean frameworkLoaded;
    private static synchronized void exposeLspFramework(ClassLoader loader) {
        if(frameworkLoaded)return;
        final String path="/system/framework/cos-wallet/oplus-fwk.jar";
        java.io.File jar=new java.io.File(path);
        if(!jar.isFile() || !jar.canRead())throw new IllegalStateException("Missing prepared wallet framework: "+path);
        try {
            // Matches LSP addDexPath: append after existing APK dex, preserving
            // FinShell's five same-name classes and their newer fields/methods.
            Class.forName("dalvik.system.BaseDexClassLoader").getMethod("addDexPath",String.class).invoke(loader,path);
            Class.forName("com.oplus.osense.task.BgRunningCallback",false,loader);
            frameworkLoaded=true;
        } catch(ReflectiveOperationException error) {
            throw new IllegalStateException("Cannot expose prepared LSP framework to wallet",error);
        }
    }
    public static void activity(Activity activity) { activityIntent(activity,activity.getIntent()); }
    public static void activityIntent(Activity activity,Intent intent) {
        if(intent!=null && intent.getBooleanExtra(MARKER,false)) {
            lockedUntil=SystemClock.elapsedRealtime()+60000; intent.removeExtra(MARKER);
        }
        if(SystemClock.elapsedRealtime()>=lockedUntil)return;
        KeyguardManager keyguard=(KeyguardManager)activity.getSystemService(Context.KEYGUARD_SERVICE);
        if(keyguard!=null && keyguard.isKeyguardLocked())activity.setShowWhenLocked(true);
    }
    public static boolean mode() {
        if(context==null)return false;
        return Settings.Global.getInt(context.getContentResolver(),"coloros_wallet_compat_enabled",0)==1;
    }
    public static String propertyOverride(String key) { return WalletIdentity.PROPERTIES.get(key); }
    public static String property(String key,String fallback) {
        String value=propertyOverride(key); if(value!=null)return value;
        try { return (String)Class.forName("android.os.SystemProperties").getMethod("get",String.class,String.class).invoke(null,key,fallback); }
        catch(Exception error) { return fallback; }
    }
    public static String property(String key) { return property(key,""); }
    public static boolean propertyBoolean(String key,boolean fallback) {
        String v=propertyOverride(key);
        if(v!=null && (v.equalsIgnoreCase("true")||v.equals("1")))return true;
        if(v!=null && (v.equalsIgnoreCase("false")||v.equals("0")))return false;
        try { return (Boolean)Class.forName("android.os.SystemProperties").getMethod("getBoolean",String.class,boolean.class).invoke(null,key,fallback); }
        catch(Exception error) { return fallback; }
    }
    public static boolean supports(String feature) {
        if(feature==null)return false;
        String s=feature.toLowerCase(Locale.ROOT);
        for(String denied:new String[]{"beam","charging","sofware.nfc","set_config","setconfig","attest","keystore","serial","imei","tee"}) if(s.contains(denied))return false;
        for(String exact:new String[]{"android.hardware.nfc","android.hardware.nfc.any","android.hardware.nfc.hce","android.hardware.nfc.hcef","android.hardware.nfc.ese","android.hardware.nfc.uicc","android.hardware.se.omapi.ese","android.hardware.se.omapi.uicc","com.nxp.mifare"})if(s.equals(exact))return true;
        if(!(s.startsWith("oplus.")||s.startsWith("com.oplus.")||s.startsWith("oppo.")||s.startsWith("com.oppo.")))return false;
        for(String part:new String[]{"nfc","ese","hce","wallet","omapi"})if(s.contains(part))return true;
        return false;
    }
    public static boolean feature(PackageManager pm,String name) { return pm.hasSystemFeature(name)||supports(name); }
    public static boolean feature(PackageManager pm,String name,int version) { return pm.hasSystemFeature(name,version)||supports(name); }
    public static int permission(PackageManager pm,String name,String pkg) {
        int result=pm.checkPermission(name,pkg);
        if(result==0 || !"com.finshell.wallet".equals(pkg))return result;
        if("com.oplus.permission.ACCESS_ESE".equals(name)||"com.miui.permission.ACCESS_ESE".equals(name)||"android.permission.SECURE_ELEMENT_PRIVILEGED_OPERATION".equals(name))return 0;
        return result;
    }
    public static PackageInfo packageInfo(PackageManager pm,String pkg,int flags) throws PackageManager.NameNotFoundException {
        PackageInfo info=pm.getPackageInfo(pkg,flags);
        if(info.applicationInfo!=null && (pkg.equals("com.oplus.eid")||pkg.equals("com.rongcard.eid")))try {
            Field field=info.applicationInfo.getClass().getField("privateFlags"); int value=field.getInt(info.applicationInfo);
            field.setInt(info.applicationInfo,pkg.equals("com.oplus.eid")?value|0x00100000:value&~0x00100000);
        } catch(ReflectiveOperationException error) { throw new IllegalStateException("eID privateFlags API unavailable",error); }
        return info;
    }
    public static String settingGlobal(ContentResolver r,String key) { return setting(key,Settings.Global.getString(r,key)); }
    public static String settingSystem(ContentResolver r,String key) { return setting(key,Settings.System.getString(r,key)); }
    private static String setting(String key,String value) {
        if(mode() && (key.equals("nfc_multise_active")||key.equals("nfc_multise_list")) && (value==null||value.trim().isEmpty()||value.equals("null")))return "Embedded SE";
        return value;
    }
    public static boolean defaultPayment(CardEmulation ce,ComponentName component,String category) {
        boolean result=ce.isDefaultServiceForCategory(component,category);
        if(result || !mode() || component==null || !"payment".equals(category))return result;
        return component.flattenToString().equals("com.finshell.wallet/com.nearme.wallet.nfc.CardService") &&
            "com.finshell.wallet/com.nearme.wallet.nfc.CardService".equals(Settings.Secure.getString(context.getContentResolver(),"nfc_payment_default_component"));
    }
    public static void headers(Object request,Map<String,Object> headers) {
        if(request==null)return;
        try {
            String url=(String)request.getClass().getMethod("getUrl").invoke(request);
            if(url==null||!url.contains("nfc/transit/"))return;
            headers.put("--p-c-model--",WalletIdentity.MODEL);
            if(headers.get("model") instanceof String)headers.put("model",WalletIdentity.MODEL);
            headers.put("otav",WalletIdentity.OTA);
        } catch(ReflectiveOperationException error) { android.util.Log.w("ColorOSWalletCompat","Transit request layout changed",error); }
    }
}
