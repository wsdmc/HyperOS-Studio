package com.android.romcompat;
import android.content.*;
import android.os.*;
import android.view.*;
import android.util.Log;
import java.lang.ref.WeakReference;
import java.lang.reflect.*;
import java.util.*;
/** Built-in FOD notifier receiver and quick-open pointer lifetime. */
public final class FodEvents {
    /* FOD notifier UP means leaving the sensor area, not leaving the screen.
       Keep it independent from the global pointer stream used by stock quick-open. */
    private static final class TouchState {
        volatile boolean pointerDown,hardwareDown,pointerSeen;
        volatile long downAt,scheduledAt,lastMoveLog;
    }
    private static final Map<Object,TouchState> touches=Collections.synchronizedMap(new WeakHashMap<Object,TouchState>());
    private static final Map<Object,WeakReference<Object>> quickIcons=Collections.synchronizedMap(new WeakHashMap<Object,WeakReference<Object>>());
    private static final Set<Object> managers=Collections.newSetFromMap(new WeakHashMap<Object,Boolean>());
    private static TouchState state(Object icon){
        synchronized(touches){
            TouchState s=touches.get(icon);
            if(s==null){s=new TouchState();touches.put(icon,s);}
            return s;
        }
    }
    private static void trace(String event,Object icon,TouchState s){
        long now=SystemClock.uptimeMillis();
        Log.i("RomFod",event+" t="+now+" pointer="+s.pointerDown+" fodArea="+s.hardwareDown
            +" seen="+s.pointerSeen+" heldMs="+(s.downAt==0?-1:now-s.downAt)
            +" scheduledMs="+(s.scheduledAt==0?-1:now-s.scheduledAt));
    }
    private static Object get(Object o,String n)throws Exception{
        if(o==null)return null;
        for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())
            try{Field f=c.getDeclaredField(n);f.setAccessible(true);return f.get(o);}catch(NoSuchFieldException ignored){}
        throw new NoSuchFieldException(n);
    }
    private static void set(Object o,String n,Object v)throws Exception{
        for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())
            try{Field f=c.getDeclaredField(n);f.setAccessible(true);f.set(o,v);return;}catch(NoSuchFieldException ignored){}
        throw new NoSuchFieldException(n);
    }
    private static Object call(Object o,String n,Object...a)throws Exception{
        for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())
            for(Method m:c.getDeclaredMethods())if(m.getName().equals(n)&&m.getParameterTypes().length==a.length){
                try{m.setAccessible(true);return m.invoke(o,a);}catch(IllegalArgumentException ignored){}
            }
        throw new NoSuchMethodException(n);
    }
    private static void associate(Object icon)throws Exception{
        Object quick=get(icon,"mMiuiGxzwQuickOpenView");
        if(quick!=null)quickIcons.put(quick,new WeakReference<Object>(icon));
    }
    public static void attach(final Object manager){
        if(!managers.add(manager))return;
        try{
            final Context c=(Context)get(manager,"mContext");
            Object icon=get(manager,"mMiuiGxzwIconView");if(icon!=null)associate(icon);
            IntentFilter filter=new IntentFilter();
            filter.addAction("com.sysuifpfix.action.FINGERPRINT_DOWN");filter.addAction("com.sysuifpfix.action.FINGERPRINT_UP");
            c.registerReceiver(new BroadcastReceiver(){
                public void onReceive(Context context,Intent intent){
                    try{
                        Object icon=get(manager,"mMiuiGxzwIconView");if(icon==null)return;
                        boolean down="com.sysuifpfix.action.FINGERPRINT_DOWN".equals(intent.getAction());
                        TouchState s=state(icon);s.hardwareDown=down;associate(icon);
                        if(down){
                            // Same order as the supplied SystemUiHooks receiver: clear
                            // an old animation touch, replay DOWN, then mark the catch.
                            call(manager,"onFpsPointerUp");
                            call(manager,"onFpsPointerDown");
                            set(icon,"isCatchDownEvent",true);
                        }else{
                            set(icon,"isCatchDownEvent",false);
                            call(manager,"onFpsPointerUp");
                        }
                        trace(down?"fodDown":"fodAreaUp",icon,s);
                    }catch(Exception e){Log.e("RomFod","touch event",e);}
                }
            },filter,"android.permission.DEVICE_POWER",new Handler(Looper.getMainLooper()),Context.RECEIVER_EXPORTED);
        }catch(Exception e){Log.e("RomFod","receiver",e);}
    }
    public static void pointer(Object icon,MotionEvent e){
        try{
            associate(icon);
            TouchState s=state(icon);
            int a=e.getActionMasked();
            if(a==MotionEvent.ACTION_DOWN){
                // Stock authentication and quick-open scheduling already validate
                // the FOD touch. Match the LSP global pointer-lifetime observer.
                s.pointerDown=true;s.pointerSeen=true;s.downAt=e.getEventTime();
                s.scheduledAt=0;s.lastMoveLog=0;trace("pointerDown",icon,s);
            }else if(a==MotionEvent.ACTION_UP||a==MotionEvent.ACTION_CANCEL){
                s.pointerDown=false;trace(a==MotionEvent.ACTION_UP?"pointerUp":"pointerCancel",icon,s);
            }else if(a==MotionEvent.ACTION_MOVE&&s.pointerDown
                     &&(s.lastMoveLog==0||(s.scheduledAt!=0&&s.lastMoveLog<s.scheduledAt))){
                s.lastMoveLog=SystemClock.uptimeMillis();trace("pointerMove",icon,s);
            }
        }catch(Exception ex){Log.w("RomFod","pointer",ex);}
    }
    public static void reschedule(Object manager){
        try{
            Object icon=get(manager,"mMiuiGxzwIconView");if(icon==null)return;associate(icon);
            Object q=get(icon,"mMiuiGxzwQuickOpenView");if(q==null)return;
            Handler h=(Handler)get(q,"mHandler");Runnable run=(Runnable)get(q,"mShowRunnable");
            TouchState s=state(icon);
            if(Boolean.TRUE.equals(get(q,"mShowed"))&&h.hasCallbacks(run)){
                h.removeCallbacks(run);h.postDelayed(run,350);
                s.scheduledAt=SystemClock.uptimeMillis();trace("showScheduled delay=350",icon,s);
            }else trace("dismissNoPending",icon,s);
        }catch(Exception e){Log.w("RomFod","quick-open delay",e);}
    }
    public static boolean allowQuickOpen(Object q){
        WeakReference<Object> ref=quickIcons.get(q);Object icon=ref==null?null:ref.get();
        if(icon!=null){
            TouchState s=state(icon);trace("showRun allow="+s.pointerDown,icon,s);
            if(s.pointerDown)return true;
        }
        try{call(q,"dismiss",1);}catch(Exception e){Log.w("RomFod","release quick-open",e);}
        return false;
    }
}
