package miui.hardware.display;
import android.os.IBinder;
public interface IDisplayFeatureManager {
    void setScreenEffect(int mode,int value,int cookie,IBinder token)throws Exception;
    final class Stub {private Stub(){}public static IDisplayFeatureManager asInterface(IBinder raw){return (IDisplayFeatureManager)raw;}}
}
