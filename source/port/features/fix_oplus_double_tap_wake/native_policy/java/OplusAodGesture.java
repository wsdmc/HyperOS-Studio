package com.android.internal.oplus;
import android.content.*;
import android.os.*;
import android.provider.Settings;
import android.util.Log;
import android.view.KeyEvent;
import java.lang.reflect.*;
import java.util.*;
/** Bridges firmware gestures to this ROM's existing MiuiAodService keycode path. */
public final class OplusAodGesture {
 public static final String ACTION="com.android.systemui.oplus.action.SINGLE_TAP_AOD";
 private static final String TAG="OplusAodGesture";
 private static final Handler MAIN=new Handler(Looper.getMainLooper());
 private static Context context;
 private static Object dozeHost;
 private static Runnable pending;
 private static long lastPulse;
 private OplusAodGesture(){}
 private static Object get(Object o,String name)throws Exception{
  for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())try{
   Field f=c.getDeclaredField(name);f.setAccessible(true);return f.get(o);
  }catch(NoSuchFieldException e){}
  throw new NoSuchFieldException(name);
 }
 private static Object invoke(Object o,String name,Class<?>[] types,Object... args)throws Exception{
  Method m=o.getClass().getMethod(name,types);m.setAccessible(true);return m.invoke(o,args);
 }
 static int setting(Class<?> table,String key,int fallback){
  if(context==null)return fallback;
  try{return (Integer)table.getMethod("getIntForUser",ContentResolver.class,String.class,int.class,int.class)
    .invoke(null,context.getContentResolver(),key,fallback,-2);}
  catch(Exception e){return fallback;}
 }
 public static boolean aodEnabled(){return setting(Settings.Secure.class,"doze_always_on",0)!=0;}
 private static int wakeMode(){
  boolean option=false;
  try{option=(Boolean)Class.forName("miui.util.FeatureParser").getMethod("getBoolean",String.class,boolean.class)
    .invoke(null,"support_wakeup_single_click",false);}catch(Exception ignored){}
  int mode=option?setting(Settings.System.class,"gesture_wakeup_option",-1):-1;
  if(mode<0)mode=setting(Settings.System.class,"gesture_wakeup",0)!=0?2:0;
  return mode>=0&&mode<=2?mode:0;
 }
 public static boolean doubleTapEnabled(){return wakeMode()==2;}
 public static boolean singleWakeEnabled(){return wakeMode()==1;}
 public static boolean singleTapEnabled(){return singleWakeEnabled()||aodEnabled();}
 public static synchronized void initialize(Context c){
  if(context!=null||c==null)return;
  context=c;
  c.registerReceiver(new BroadcastReceiver(){public void onReceive(Context ignored,Intent intent){
   if(ACTION.equals(intent.getAction()))pulse("firmware single tap");
  }},new IntentFilter(ACTION),"android.permission.DEVICE_POWER",MAIN,Context.RECEIVER_EXPORTED);
 }
 public static void bindDoze(Object owner){
  dozeHost=owner;
  try{initialize((Context)get(owner,"mContext"));}catch(Exception e){Log.e(TAG,"doze binding failed",e);}
 }
 public static void cancelSingle(){
  if(pending!=null)MAIN.removeCallbacks(pending);pending=null;
 }
 public static void onSingleTap(Object powerInteractor){
  cancelSingle();
  if(!OplusSensorCompat.allowAodTap())return;
  if(singleWakeEnabled()){
   try{invoke(powerInteractor,"wakeUpIfDozing",new Class<?>[]{int.class,String.class},15,"PULSING_SINGLE_TAP");}
   catch(Exception e){Log.e(TAG,"single wake failed",e);}
   return;
  }
  if(!aodEnabled())return;
  pending=()->{pending=null;pulse("AOD touch");};
  MAIN.postDelayed(pending,doubleTapEnabled()?280:0);
 }
 public static boolean blockContainerTouch(){
  Object owner=dozeHost;
  if(owner==null)return false;
  try{return dozing(owner)&&!OplusSensorCompat.allowAodTap();}
  catch(Exception e){Log.e(TAG,"AOD container state unavailable",e);return false;}
 }
 public static void movement(){MAIN.post(()->pulse("movement sensor"));}
 private static boolean dozing(Object owner)throws Exception{
  Object state=get(owner,"mStatusBarStateController");
  return (Boolean)invoke(state,"isDozing",new Class<?>[]{});
 }
 private static void dispatch(Object target,Bundle event)throws Exception{
  invoke(target,"onSystemUIAction",new Class<?>[]{int.class,Bundle.class},0x100,event);
 }
 private static void pulse(String reason){
  Object owner=dozeHost;
  if(owner==null||!aodEnabled()||!OplusSensorCompat.allowAodTap())return;
  long now=SystemClock.uptimeMillis();
  if(now-lastPulse<350)return;
  try{
   if(!dozing(owner))return;
   Bundle event=new Bundle();event.putParcelable("keyEvent",new KeyEvent(now,now,KeyEvent.ACTION_DOWN,354,0));
   Object plugin=get(owner,"mDozePlugin");
   boolean single=false;
   if(plugin!=null){
    for(Method m:owner.getClass().getDeclaredMethods())if(m.getName().equals("supportPluginSingleInstance")){
     m.setAccessible(true);single=(Boolean)m.invoke(null,plugin);break;
    }
   }
   int delivered=0;
   if(single){dispatch(plugin,event);delivered++;}
   else{
    Object services=get(owner,"dozeServices");
    if(services instanceof List)for(Object service:new ArrayList<>((List<?>)services)){
     dispatch(service,event);delivered++;
    }
   }
   if(delivered>0){lastPulse=now;Log.i(TAG,"10-second AOD request: "+reason);}
   else Log.w(TAG,"AOD service is not connected");
  }catch(Exception e){Log.e(TAG,"AOD dispatch failed",e);}
 }
}
