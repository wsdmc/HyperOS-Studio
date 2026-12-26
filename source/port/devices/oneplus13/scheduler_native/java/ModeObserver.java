import android.content.*;
import android.database.ContentObserver;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import java.lang.reflect.*;
import android.util.Log;

/** Init-owned root app_process observer. Binder polling covers provider notifications lost to external clients. */
public final class ModeObserver {
    static final Uri URI=Uri.parse("content://com.miui.powerkeeper.configure/GlobalFeatureTable");
    static Handler handler;static ContentResolver resolver;static String last="unavailable";
    static long lastRead=0;
    static Bundle externalCall(String authority,String method,String arg,Bundle extras)throws Exception{
        Object am=Class.forName("android.app.ActivityManager").getMethod("getService").invoke(null);
        Class<?> api=Class.forName("android.app.IActivityManager");IBinder token=new Binder();
        Object holder=api.getMethod("getContentProviderExternal",String.class,int.class,IBinder.class,String.class).invoke(am,authority,0,token,"scheduler-mode");
        if(holder==null)return null;
        try{
            Object provider=holder.getClass().getField("provider").get(holder);
            AttributionSource src=new AttributionSource.Builder(android.os.Process.myUid()).setPackageName("com.android.shell").build();
            return (Bundle)Class.forName("android.content.IContentProvider").getMethod("call",AttributionSource.class,String.class,String.class,String.class,Bundle.class).invoke(provider,src,authority,method,arg,extras);
        }finally{api.getMethod("removeContentProviderExternal",String.class,IBinder.class).invoke(am,authority,token);}
    }
    static int setting(String table,String key)throws Exception{Bundle e=new Bundle();e.putInt("_user",0);Bundle b=externalCall("settings","GET_"+table,key,e);return b!=null&&"1".equals(b.getString("value"))?1:0;}
    static void read(){
        lastRead=SystemClock.elapsedRealtime();
        try{
            Bundle extras=new Bundle();extras.putInt("userId",0);
            Bundle b=externalCall(URI.getAuthority(),"GlobalFeatureTablequery",null,extras);
            String mode=b==null?null:b.getString("userConfigureStatus");
            int low=setting("global","low_power");
            int save=setting("system","POWER_SAVE_MODE_OPEN");
            if(mode==null||!mode.matches("[a-z_]+")){last="unavailable";return;}
            last="state "+low+" "+save+" "+mode;
        }catch(Exception e){last="unavailable";Log.w("SchedulerMode", "Mode read failed", e);}
    }
    static final Runnable refresh=()->{read();System.out.println(last);System.out.flush();};
    public static void main(String[] args)throws Exception{
        Looper.prepareMainLooper();handler=new Handler(Looper.getMainLooper());
        Class<?> at=Class.forName("android.app.ActivityThread");
        Object thread=at.getMethod("systemMain").invoke(null);
        Context context=(Context)at.getMethod("getSystemContext").invoke(thread);
        // Attribution belongs to android, whose UID matches the root process context.
        resolver=context.getContentResolver();
        ContentObserver observer=new ContentObserver(handler){@Override public void onChange(boolean self){handler.removeCallbacks(refresh);handler.postDelayed(refresh,120);}};
        resolver.registerContentObserver(URI,true,observer);
        resolver.registerContentObserver(Settings.Global.getUriFor("low_power"),false,observer);
        resolver.registerContentObserver(Settings.System.getUriFor("POWER_SAVE_MODE_OPEN"),false,observer);
        handler.post(new Runnable(){public void run(){if(SystemClock.elapsedRealtime()-lastRead>=1500 || lastRead==0)read();System.out.println(last);System.out.flush();handler.postDelayed(this,2000);}});
        Looper.loop();
    }
}
