package android.os;
public final class SystemProperties {
 public static boolean enabled; public static int reads;
 private SystemProperties() {}
 public static boolean getBoolean(String key,boolean fallback) {assert key.equals("debug.flicker.candidate.enabled") && !fallback;++reads;return enabled;}
}
