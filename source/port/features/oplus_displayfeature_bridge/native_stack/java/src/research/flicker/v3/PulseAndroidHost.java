package research.flicker.v3;

import android.database.ContentObserver;
import android.net.Uri;
import android.os.Handler;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** DPC hooks enqueue work; only the private worker performs Binder/provider IO. */
public final class PulseAndroidHost {
    public static final String KEY="display_single_pulse_eyeprotection_switch";
    private static final ScheduledExecutorService WORK=Executors.newSingleThreadScheduledExecutor(task->{
        Thread t=new Thread(task,"op13-pulse-v3");t.setDaemon(true);return t;});
    private static final Object LOCK=new Object();
    private static Session active;
    private static Object pendingController;
    private static int pendingPower;
    private static long generation;
    private static final class Session {
        final Object dpc;final long epoch;final PulseRequests requests=new PulseRequests();
        volatile boolean closed;volatile int user=-1,power;
        Object resolver,service;Method recompute,read,unregister,effect;ContentObserver observer;
        Session(Object value,long id){dpc=value;epoch=id;}
    }
    private PulseAndroidHost(){}
    private static Object call(Method m,Object target,Object... args)throws Exception{return m.invoke(target,args);}
    private static Field field(Class<?> type,String name)throws Exception{Field f=type.getDeclaredField(name);f.setAccessible(true);return f;}
    private static boolean current(Session s){synchronized(LOCK){return active==s&&!s.closed;}}
    private static int currentUser()throws Exception{return (Integer)Class.forName("android.app.ActivityManager").getMethod("getCurrentUser").invoke(null);}
    public static void attach(Object dpc){
        // getDisplayId only reads DPC state. Reject secondary displays before
        // touching the one default-display pending slot; no provider/Binder IO.
        try{
            if(dpc==null||!dpc.getClass().getName().equals("com.android.server.display.DisplayPowerController"))return;
            if((Integer)dpc.getClass().getMethod("getDisplayId").invoke(dpc)!=0)return;
        }catch(Exception|LinkageError failure){return;}
        final long expected;
        synchronized(LOCK){if((active!=null&&active.dpc==dpc)||pendingController==dpc)return;pendingController=dpc;pendingPower=0;expected=++generation;}
        WORK.execute(()->{
            try{
                final Session s;
                final Session old;
                synchronized(LOCK){if(expected!=generation||pendingController!=dpc)return;
                    old=active;if(old!=null){old.closed=true;old.requests.suspend();}
                    s=new Session(dpc,expected);s.power=pendingPower;active=s;pendingController=null;}
                if(old!=null)cleanup(old);
                Object context=field(dpc.getClass(),"mContext").get(dpc);
                // ContextImpl can be non-public: invoke the public API owner,
                // not a method whose declaring concrete class is inaccessible.
                s.resolver=Class.forName("android.content.Context").getMethod("getContentResolver").invoke(context);
                s.recompute=dpc.getClass().getMethod("updateBrightness");
                bindUser(s,currentUser());
            }catch(Exception|LinkageError failure){detach(dpc);}
        });
    }
    public static void detach(Object dpc){
        final Session s;
        synchronized(LOCK){if(pendingController==dpc){pendingController=null;++generation;}
            s=active;if(s==null||s.dpc!=dpc)return;s.closed=true;s.requests.suspend();active=null;++generation;}
        WORK.execute(()->cleanup(s));
    }
    public static void userChanging(Object dpc,int user){
        synchronized(LOCK){if(active==null||active.dpc!=dpc)return;active.requests.suspend();active.user=-1;}
    }
    public static void userChanged(Object dpc,int user){
        final Session s;synchronized(LOCK){s=active;if(s==null||s.dpc!=dpc)return;}
        WORK.execute(()->{try{if(current(s))bindUser(s,user);}catch(Exception|LinkageError failure){s.requests.suspend();}});
    }
    public static void cycle(Object dpc,int screenState){
        final Session s;final boolean changed;
        synchronized(LOCK){if(pendingController==dpc)pendingPower=screenState;
            s=active;if(s==null||s.dpc!=dpc)return;changed=s.power!=screenState;s.power=screenState;
            if(screenState!=2)s.requests.suspend();}
        if(changed)WORK.execute(()->refresh(s,false));
    }
    private static void bindUser(Session s,int user)throws Exception{
        if(user<0||!current(s))return;cleanup(s);s.user=user;
        Class<?> resolver=Class.forName("android.content.ContentResolver");
        Class<?> secure=Class.forName("android.provider.Settings$Secure");
        s.read=secure.getMethod("getStringForUser",resolver,String.class,int.class);
        s.unregister=resolver.getMethod("unregisterContentObserver",ContentObserver.class);
        Uri uri=(Uri)secure.getMethod("getUriFor",String.class).invoke(null,KEY);
        s.observer=new ContentObserver((Handler)null){
            @Override public void onChange(boolean self){WORK.execute(()->refresh(s,true));}
            @Override public void onChange(boolean self,Uri changed){if(changed==null||uri.equals(changed))onChange(self);}
            @Override public void onChange(boolean self,Uri changed,int flags){onChange(self,changed);}
        };
        resolver.getMethod("registerContentObserver",Uri.class,boolean.class,ContentObserver.class,int.class)
            .invoke(s.resolver,uri,false,s.observer,user);
        refresh(s,true);
    }
    private static void cleanup(Session s){
        if(s.observer!=null&&s.unregister!=null){try{s.unregister.invoke(s.resolver,s.observer);}catch(Exception ignored){}}
        s.observer=null;
    }
    private static void refresh(Session s,boolean explicit){
        try{
            if(!current(s)||s.user<0||s.user!=currentUser())return;
            int ui=PulseRequests.parse((String)s.read.invoke(null,s.resolver,KEY,s.user));
            if(!current(s)||s.user!=currentUser())return;
            s.requests.update(s.user,ui,s.power==2,explicit);
            PulseRequests.Backend backend=new PulseRequests.Backend(){
                public void issue(int value)throws Exception{
                    if(!current(s)||s.user!=currentUser()||s.power!=2)throw new IllegalStateException("stale request");
                    Class<?> binder=Class.forName("android.os.IBinder");
                    Object raw=Class.forName("android.os.ServiceManager").getMethod("getService",String.class).invoke(null,"displayfeature");
                    if(raw==null)throw new IllegalStateException("displayfeature absent");
                    Class<?> api=Class.forName("miui.hardware.display.IDisplayFeatureManager");
                    Object service=Class.forName("miui.hardware.display.IDisplayFeatureManager$Stub").getMethod("asInterface",binder).invoke(null,raw);
                    Method effect=api.getMethod("setScreenEffect",int.class,int.class,int.class,binder);
                    call(effect,service,PulseRequests.MODE,value,PulseRequests.COOKIE,null);
                }
                public void recompute()throws Exception{if(current(s)&&s.power==2&&s.user==currentUser())s.recompute.invoke(s.dpc);}
            };
            final long request=s.requests.drive(backend);
            if(request!=0)WORK.schedule(()->{
                if(current(s)&&s.requests.current(request)){try{backend.recompute();}catch(Exception failure){s.requests.suspend();}}
            },100,TimeUnit.MILLISECONDS);
        }catch(Exception|LinkageError failure){s.requests.suspend();}
    }
}
