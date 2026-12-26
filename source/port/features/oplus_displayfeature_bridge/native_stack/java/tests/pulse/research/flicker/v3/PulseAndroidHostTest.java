package research.flicker.v3;
import android.app.ActivityManager;
import android.os.IBinder;
import android.os.ServiceManager;
import android.provider.Settings;
import com.android.server.display.DisplayPowerController;
import miui.hardware.display.IDisplayFeatureManager;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;
public final class PulseAndroidHostTest {
    private static int checks;
    private static void check(boolean value){++checks;if(!value)throw new AssertionError("check "+checks);}
    private static void await(BooleanSupplier condition)throws Exception{long end=System.nanoTime()+2_000_000_000L;
        while(!condition.getAsBoolean()&&System.nanoTime()<end)Thread.yield();check(condition.getAsBoolean());}
    public static final class Service implements IDisplayFeatureManager,IBinder {
        volatile int calls,last=-1;volatile CountDownLatch entered,release;
        public synchronized void setScreenEffect(int mode,int value,int cookie,IBinder token)throws Exception{
            check(mode==PulseRequests.MODE&&cookie==PulseRequests.COOKIE&&token==null);++calls;last=value;
            if(entered!=null){entered.countDown();if(!release.await(2,TimeUnit.SECONDS))throw new IllegalStateException("timeout");}}
    }
    public static void main(String[] args)throws Exception{
        Service service=new Service();ServiceManager.service=service;ActivityManager.user=0;Settings.Secure.values.put(0,"1");
        DisplayPowerController dpc=new DisplayPowerController();PulseAndroidHost.attach(dpc);PulseAndroidHost.cycle(dpc,2);
        await(()->service.calls==1);check(service.last==1);await(()->dpc.recomputes>=2);
        Settings.Secure.values.put(0,"0");dpc.mContext.resolver.changed();await(()->service.calls==2);check(service.last==0);
        PulseAndroidHost.cycle(dpc,1);Settings.Secure.values.put(0,"2");dpc.mContext.resolver.changed();
        Thread.sleep(120);check(service.calls==2);
        PulseAndroidHost.cycle(dpc,2);await(()->service.calls==3);check(service.last==2);
        PulseAndroidHost.userChanging(dpc,1);ActivityManager.user=1;Settings.Secure.values.put(1,"0");PulseAndroidHost.userChanged(dpc,1);
        await(()->service.calls==4);check(service.last==0&&dpc.mContext.resolver.user==1);
        service.entered=new CountDownLatch(1);service.release=new CountDownLatch(1);Settings.Secure.values.put(1,"1");dpc.mContext.resolver.changed();
        check(service.entered.await(2,TimeUnit.SECONDS));PulseAndroidHost.detach(dpc);service.release.countDown();
        await(()->dpc.mContext.resolver.observer==null);check(service.calls==5);
        Settings.Secure.values.put(1,"2");dpc.mContext.resolver.changed();Thread.sleep(120);check(service.calls==5);
        DisplayPowerController stopped=new DisplayPowerController();PulseAndroidHost.attach(stopped);PulseAndroidHost.detach(stopped);
        PulseAndroidHost.cycle(stopped,2);Thread.sleep(120);check(service.calls==5&&stopped.mContext.resolver.observer==null);
        // While a previous Binder call occupies the worker, a secondary DPC
        // must not overwrite a pending replacement default-display attach.
        Service concurrent=new Service();ServiceManager.service=concurrent;
        concurrent.entered=new CountDownLatch(1);concurrent.release=new CountDownLatch(1);
        DisplayPowerController previous=new DisplayPowerController();
        PulseAndroidHost.attach(previous);PulseAndroidHost.cycle(previous,2);
        check(concurrent.entered.await(2,TimeUnit.SECONDS));PulseAndroidHost.detach(previous);
        DisplayPowerController replacement=new DisplayPowerController(),secondary=new DisplayPowerController(1);
        PulseAndroidHost.attach(replacement);PulseAndroidHost.cycle(replacement,2);
        PulseAndroidHost.attach(secondary);PulseAndroidHost.cycle(secondary,2);
        concurrent.release.countDown();await(()->concurrent.calls==2);
        check(replacement.mContext.resolver.observer!=null&&secondary.mContext.resolver.observer==null);
        PulseAndroidHost.detach(replacement);await(()->replacement.mContext.resolver.observer==null);
        System.out.println("PASS "+checks+" actual Android host/observer/DPC adapter checks with platform substitutes");
    }
}
