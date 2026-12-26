package com.android.server.policy.oplus;
import android.content.*;
import android.database.ContentObserver;
import android.hardware.*;
import android.media.AudioManager;
import android.os.*;
import android.provider.Settings;
import android.view.*;
import android.util.Log;
import java.io.*;
import java.lang.reflect.*;
import java.util.concurrent.*;
import com.android.internal.oplus.OplusWakeHardware;
/** ROM input-policy adapter, derived from OP13HyperOSFix; no Xposed dependency. */
public final class OplusWakePolicy {
 private static final String TAG="OplusWakePolicy";
 private static final String TOUCH="vendor.oplus.hardware.touch.IOplusTouch";
 private static final ExecutorService WORK=Executors.newSingleThreadExecutor();
 private static volatile State state;
 private OplusWakePolicy(){}
 private static Object field(Object o,String n)throws Exception {
  for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())try{
   Field f=c.getDeclaredField(n);f.setAccessible(true);return f.get(o);
  }catch(NoSuchFieldException e){}
  throw new NoSuchFieldException(n);
 }
 private static Object call(Object o,String n,Class<?>[] types,Object... a)throws Exception{
  Method m=o.getClass().getMethod(n,types);m.setAccessible(true);return m.invoke(o,a);
 }
 public static synchronized void initialize(Object pwm) {
  if(state!=null)return;
  try { state=new State((Context)field(pwm,"mContext"),(Handler)field(pwm,"mHandler")); }
  catch(Exception e){Log.e(TAG,"initialization failed",e);}
 }
 public static boolean intercept(Object pwm,KeyEvent event){
  State s=state;if(s==null)return false;
  InputDevice d=event.getDevice();String name=d==null?"":d.getName();
  if(event.getScanCode()==OplusWakeHardware.FOD_SCAN && name.equals(OplusWakeHardware.FOD_INPUT)){
   if(event.getRepeatCount()==0 && (event.getAction()==KeyEvent.ACTION_DOWN || event.getAction()==KeyEvent.ACTION_UP)){
    String action=event.getAction()==KeyEvent.ACTION_DOWN?"com.sysuifpfix.action.FINGERPRINT_DOWN":"com.sysuifpfix.action.FINGERPRINT_UP";
    Intent intent=new Intent(action).setPackage("com.android.systemui").addFlags(Intent.FLAG_RECEIVER_FOREGROUND);
    s.context.sendBroadcast(intent,"android.permission.DEVICE_POWER");
   }
   return true;
  }
  if(event.getScanCode()!=OplusWakeHardware.TOUCH_SCAN || !s.isTouch(name))return false;
  if(event.getAction()==KeyEvent.ACTION_DOWN && event.getRepeatCount()==0){
   s.readGesture();
  }
  return true;
 }
 private static int secureSetting(Context c,String key,int fallback){
  try{return (Integer)Settings.Secure.class.getMethod("getIntForUser",ContentResolver.class,String.class,int.class,int.class)
    .invoke(null,c.getContentResolver(),key,fallback,-2);}
  catch(Exception e){return Settings.Secure.getInt(c.getContentResolver(),key,fallback);}
 }
 private static int setting(Context c,String key,int fallback){
  try {return (Integer)Settings.System.class.getMethod("getIntForUser",ContentResolver.class,String.class,int.class,int.class)
    .invoke(null,c.getContentResolver(),key,fallback,-2);}
  catch(Exception e){return Settings.System.getInt(c.getContentResolver(),key,fallback);}
 }
 private static IBinder touch()throws Exception{
  return (IBinder)Class.forName("android.os.ServiceManager").getMethod("checkService",String.class).invoke(null,TOUCH+"/default");
 }
 private static int node(IBinder b,int panel,int node,String value)throws Exception{
  Parcel p=Parcel.obtain(),r=Parcel.obtain();
  try{p.writeInterfaceToken(TOUCH);p.writeInt(panel);p.writeInt(node);p.writeString(value);
   if(!b.transact(4,p,r,0))throw new IOException("touchWriteNodeFile unavailable");
   r.readException();int result=r.readInt();
   // Oplus variants return either success=1 or the number of ASCII bytes written.
   return result==value.length()?1:result;
  }finally{p.recycle();r.recycle();}
 }
 // The coordinate node begins with a decimal gesture ID, then CSV/space/colon.
 static int gestureType(String value){
  if(value==null)return -1;
  return Integer.parseInt(value.trim().split("[,\\s:]",2)[0]);
 }
 private static final class State implements SensorEventListener {
  final Context context; final Handler handler; final PowerManager power;
  final SensorManager sensors; final Sensor proximity; final AudioManager audio;
  final boolean useOption;
  final ContentObserver observer;
  volatile int generation;
  volatile IBinder backend;
  int mode,lastSlider=-1,backendMode=-1;
  boolean registered,near,known,aodEnabled;
  long firstTap=-1,cooldownUntil;
  Runnable pending;
  final Runnable sliderWork=this::applySlider;
  State(Context c,Handler h)throws Exception{
   context=c;handler=h;power=c.getSystemService(PowerManager.class);
   sensors=c.getSystemService(SensorManager.class);proximity=sensors.getDefaultSensor(Sensor.TYPE_PROXIMITY,true);
   audio=c.getSystemService(AudioManager.class);
   boolean option=false;
   try{option=(Boolean)Class.forName("miui.util.FeatureParser").getMethod("getBoolean",String.class,boolean.class)
       .invoke(null,"support_wakeup_single_click",false);}catch(Exception ignored){}
   useOption=option;
   observer=new ContentObserver(h){public void onChange(boolean selfChange){refresh();}};
   for(String key:new String[]{"gesture_wakeup","gesture_wakeup_option"}){
    ContentResolver.class.getMethod("registerContentObserver",android.net.Uri.class,boolean.class,ContentObserver.class,int.class)
      .invoke(c.getContentResolver(),Settings.System.getUriFor(key),false,observer,-1);
   }
   ContentResolver.class.getMethod("registerContentObserver",android.net.Uri.class,boolean.class,ContentObserver.class,int.class)
     .invoke(c.getContentResolver(),Settings.Secure.getUriFor("doze_always_on"),false,observer,-1);
   IntentFilter filter=new IntentFilter();filter.addAction(Intent.ACTION_SCREEN_ON);
   filter.addAction(Intent.ACTION_SCREEN_OFF);filter.addAction("android.intent.action.USER_SWITCHED");
   c.registerReceiver(new BroadcastReceiver(){public void onReceive(Context ignored,Intent i){refresh();}},
      filter,null,h,Context.RECEIVER_NOT_EXPORTED);
   handler.post(this::refresh);
  }
  boolean isTouch(String name){return name.equals(OplusWakeHardware.TOUCH_INPUT);}
  void refresh(){
   int old=mode;
   mode=useOption?setting(context,"gesture_wakeup_option",-1):-1;
   if(mode<0)mode=setting(context,"gesture_wakeup",0)!=0?2:0;
   if(mode<0||mode>2)mode=0;
   aodEnabled=secureSetting(context,"doze_always_on",0)!=0;
   if((mode==0&&!aodEnabled)||power.isInteractive()){
    if(pending!=null)handler.removeCallbacks(pending);pending=null;firstTap=-1;
   }
   boolean need=(mode!=0||aodEnabled)&&!power.isInteractive();
   if(need&&!registered&&proximity!=null){known=false;near=false;registered=sensors.registerListener(this,proximity,SensorManager.SENSOR_DELAY_NORMAL,handler);}
   else if(!need&&registered){sensors.unregisterListener(this);registered=false;known=false;near=false;}
   int target=mode|(aodEnabled?4:0);
   int current=++generation;
   WORK.execute(()->configure(target,current,0));
   if(old!=mode)Log.i(TAG,"system wake mode="+mode);
  }
  void retry(int target,int current,int attempt){
   if(attempt<4)handler.postDelayed(()->{
    if(current==generation)WORK.execute(()->configure(target,current,attempt+1));
   },1500);
  }
  // backendMode and backend replacement are owned by the single worker.
  void configure(int target,int current,int attempt){
   if(current!=generation)return;
   try{
    IBinder b=backend;
    if(b==null||!b.isBinderAlive()){
     b=touch();if(b==null){retry(target,current,attempt);return;}
     backend=b;backendMode=-1;
     final IBinder connected=b;
     b.linkToDeath(()->WORK.execute(()->{
      if(backend!=connected)return;
      backend=null;backendMode=-1;handler.post(this::refresh);
     }),0);
    }
    if(current!=generation||backendMode==target)return;
    // C17 node1=double_tap_enable; node21=double_tap_enable_indep.
    // Independently arm AOD single taps and the selected lockscreen wake gesture.
    int wake=target&3;
    boolean single=(target&4)!=0||wake==1;
    int mask=(single?Integer.parseInt(OplusWakeHardware.SINGLE_MASK):0)
      |(wake==2?Integer.parseInt(OplusWakeHardware.DOUBLE_MASK):0);
    if(mask!=0){
     if(node(b,OplusWakeHardware.PANEL,OplusWakeHardware.ENABLE_NODE,single?OplusWakeHardware.SINGLE_ENABLE:OplusWakeHardware.DOUBLE_ENABLE)!=1
       ||node(b,OplusWakeHardware.PANEL,OplusWakeHardware.MASK_NODE,Integer.toString(mask))!=1)
      throw new IOException("gesture enable rejected");
    }else{
     if(node(b,OplusWakeHardware.PANEL,OplusWakeHardware.MASK_NODE,"0")!=1
       ||node(b,OplusWakeHardware.PANEL,OplusWakeHardware.ENABLE_NODE,"0")!=1)
      throw new IOException("gesture disable rejected");
    }
    backendMode=target;Log.i(TAG,"touch gesture enabled="+target);
   }catch(Exception e){backendMode=-1;Log.e(TAG,"touch gesture configuration failed",e);retry(target,current,attempt);}
  }
  boolean allows(){return proximity==null||(registered&&known&&!near);}
  void readGesture(){
   final long received=SystemClock.uptimeMillis();
   final PowerManager.WakeLock lock=power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,TAG+":gesture");
   lock.acquire(1500);
   WORK.execute(()->{
    int gesture=-1;
    try{
     IBinder b=backend;if(b==null||!b.isBinderAlive())b=touch();
     if(b==null)throw new IOException("touch service missing");
     Parcel p=Parcel.obtain(),r=Parcel.obtain();
     try{
      p.writeInterfaceToken(TOUCH);p.writeInt(OplusWakeHardware.PANEL);p.writeInt(OplusWakeHardware.COORD_NODE);
      if(!b.transact(3,p,r,0))throw new IOException("touchReadNodeFile unavailable");
      r.readException();String value=r.readString();
      gesture=gestureType(value);
     }finally{p.recycle();r.recycle();}
    }catch(Exception e){Log.e(TAG,"gesture read failed",e);}
    final int detected=gesture;
    handler.post(()->{
     try{
      long now=SystemClock.uptimeMillis();
      if(now-received>1500||(mode==0&&!aodEnabled)||power.isInteractive()||!allows()||now<cooldownUntil)return;
      if(detected==OplusWakeHardware.DOUBLE_GESTURE&&mode==2){
       if(pending!=null)handler.removeCallbacks(pending);pending=null;firstTap=-1;
       cooldownUntil=now+500;wake();
      }else if(detected==OplusWakeHardware.SINGLE_GESTURE)tap();
     }finally{
      if(pending!=null)handler.postDelayed(()->{if(lock.isHeld())lock.release();},300);
      else if(lock.isHeld())lock.release();
     }
    });
   });
  }
  void tap(){
   if((mode==0&&!aodEnabled)||power.isInteractive())return;
   long now=SystemClock.uptimeMillis();if(now<cooldownUntil)return;
   if(mode==1){if(allows())wake();cooldownUntil=now+500;return;}
   if(mode==0){if(aodEnabled&&allows())singleAod();cooldownUntil=now+350;return;}
   if(firstTap>=0&&now-firstTap<=280){
    if(pending!=null)handler.removeCallbacks(pending);pending=null;firstTap=-1;
    cooldownUntil=now+500;if(allows())wake();return;
   }
   if(pending!=null)handler.removeCallbacks(pending);
   firstTap=now;
   pending=()->{pending=null;firstTap=-1;if(aodEnabled&&!power.isInteractive()&&allows())singleAod();};
   handler.postDelayed(pending,280);
  }
  void wake(){
   try{call(power,"wakeUp",new Class<?>[]{long.class,int.class,String.class},SystemClock.uptimeMillis(),4,"android.policy:OPLUS_DOUBLE_TAP");}
   catch(Exception e){Log.e(TAG,"wake failed",e);}
  }
  void singleAod(){
   if(!aodEnabled||!allows())return;
   Intent intent=new Intent("com.android.systemui.oplus.action.SINGLE_TAP_AOD")
     .setPackage("com.android.systemui").addFlags(Intent.FLAG_RECEIVER_FOREGROUND);
   context.sendBroadcast(intent,"android.permission.DEVICE_POWER");
  }
  void slider(){handler.removeCallbacks(sliderWork);handler.postDelayed(sliderWork,8);}
  void applySlider(){
   try(BufferedReader r=new BufferedReader(new FileReader(OplusWakeHardware.SLIDER_PATH))){
    int p=Integer.parseInt(r.readLine().trim());if(p<1||p>3)return;
    int target=p-1;
    int current=(Integer)call(audio,"getRingerModeInternal",new Class<?>[]{});
    if(lastSlider==p&&current==target)return;
    call(audio,"setRingerModeInternal",new Class<?>[]{int.class},target);lastSlider=p;
    Log.i(TAG,"slider="+p+" ringer="+target);
   }catch(Exception e){Log.e(TAG,"slider read/update failed",e);}
  }
  public void onSensorChanged(SensorEvent e){
   if(e.values.length==0)return;
   near=e.values[0]<Math.min(1f,Math.max(.1f,e.sensor.getMaximumRange()));known=true;
  }
  public void onAccuracyChanged(Sensor s,int a){}
 }
}
