package android.os;
public final class ServiceManager {
    private ServiceManager(){}
    public static volatile IBinder service;
    public static IBinder getService(String name){if(!"displayfeature".equals(name))throw new AssertionError(name);return service;}
}
