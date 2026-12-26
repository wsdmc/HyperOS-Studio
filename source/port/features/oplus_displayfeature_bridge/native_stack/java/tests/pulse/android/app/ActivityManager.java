package android.app;
public final class ActivityManager {
    private ActivityManager(){}
    public static volatile int user;
    public static int getCurrentUser(){return user;}
}
