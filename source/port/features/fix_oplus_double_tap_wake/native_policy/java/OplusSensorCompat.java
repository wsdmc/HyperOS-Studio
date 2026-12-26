package com.android.internal.oplus;
import android.content.*;
import android.hardware.*;
import android.database.ContentObserver;
import android.provider.Settings;
import android.os.*;
import android.util.Log;
import java.lang.reflect.*;
/** Sensor selection and interpretation only for the owning SystemUI listeners. */
public final class OplusSensorCompat implements SensorEventListener {
 private static final String TAG="OplusSensorCompat";
 private static OplusSensorCompat gate;
 private static volatile String pickupName;
 private final SensorManager manager; private final Sensor proximity,motion;
 private final PowerManager power; private final Handler handler=new Handler(Looper.getMainLooper());
 private volatile boolean known,near,nonuiNear;private boolean registered,motionRegistered,sleeping;
 private long motionAt;private float lastMotion=Float.NaN;
 public static Sensor pickup(SensorManager m,int ignored,boolean wakeup){
  Sensor s=m.getDefaultSensor(OplusWakeHardware.PICKUP_TYPE,true);pickupName=s==null?null:s.getName();return s;
 }
 public static boolean pickupName(String expected,String actual,boolean ignoreCase){
  return pickupName!=null&&pickupName.equals(actual);
 }
 public static Sensor movement(SensorManager m,int ignored,boolean wakeup){return m.getDefaultSensor(OplusWakeHardware.MOVEMENT_TYPE,true);}
 public static Sensor pocket(SensorManager m,int ignored,boolean wakeup){return m.getDefaultSensor(Sensor.TYPE_PROXIMITY,true);}
 public static float[] values(SensorEvent e){
  if(e==null)return null;
  if(e.values==null||e.values.length==0)return e.values;
  float converted=value(e);
  if(converted==e.values[0])return e.values;
  float[] copy=e.values.clone();copy[0]=converted;return copy;
 }
 private static float value(SensorEvent e){
  if(e==null||e.values==null||e.values.length==0)return 0;
  float v=e.values[0];int type=e.sensor.getType();
  if(type==OplusWakeHardware.PICKUP_TYPE)return v==0?1:v==1?0:v;
  if(type==OplusWakeHardware.MOVEMENT_TYPE)return v==1?2:v==2?1:v;
  if(type==Sensor.TYPE_PROXIMITY)return v==0?1:0;
  return v;
 }
 private static Object get(Object o,String name)throws Exception{
  for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())try{
   Field f=c.getDeclaredField(name);f.setAccessible(true);return f.get(o);
  }catch(NoSuchFieldException e){}
  throw new NoSuchFieldException(name);
 }
 public static void prepareFod(Object owner){
  try{
   SensorManager m=(SensorManager)get(owner,"mSensorManager");
   Field f=owner.getClass().getDeclaredField("mSupportNonuiSensor");f.setAccessible(true);
   f.setBoolean(owner,m!=null&&m.getDefaultSensor(Sensor.TYPE_PROXIMITY,true)!=null);
  }catch(Exception e){Log.e(TAG,"FOD proximity selection failed",e);}
 }
 public static synchronized void initialize(Context context){
  if(gate==null&&context!=null)gate=new OplusSensorCompat(context);
 }
 public static boolean allowAodTap(){
  OplusSensorCompat g=gate;
  if(g==null)return true;
  if(g.nonuiNear||g.known&&g.near)return false;
  // A real proximity sensor must report far before any AOD gesture proceeds.
  return g.proximity==null||(g.registered&&g.known&&!g.near);
 }
 public static void sleeping(){
  OplusSensorCompat g=gate;if(g==null)return;
  g.sleeping=true;g.update();
 }
 public static void waking(){
  OplusSensorCompat g=gate;if(g==null)return;
  g.sleeping=false;g.nonuiNear=false;OplusAodGesture.cancelSingle();g.update();
 }
 public static void noteNonUi(int mode){
  OplusSensorCompat g=gate;if(g!=null)g.nonuiNear=mode!=0;
 }
 private OplusSensorCompat(Context c){
  manager=c.getSystemService(SensorManager.class);power=c.getSystemService(PowerManager.class);
  proximity=manager.getDefaultSensor(Sensor.TYPE_PROXIMITY,true);
  motion=manager.getDefaultSensor(OplusWakeHardware.MOVEMENT_TYPE,true);
  OplusAodGesture.initialize(c);
  IntentFilter f=new IntentFilter();f.addAction(Intent.ACTION_SCREEN_ON);f.addAction(Intent.ACTION_SCREEN_OFF);
  f.addAction("android.intent.action.USER_SWITCHED");
  c.registerReceiver(new BroadcastReceiver(){public void onReceive(Context c,Intent i){update();}},
    f,null,handler,Context.RECEIVER_NOT_EXPORTED);
  ContentObserver observer=new ContentObserver(handler){public void onChange(boolean self){update();}};
  try{
   ContentResolver.class.getMethod("registerContentObserver",android.net.Uri.class,boolean.class,ContentObserver.class,int.class)
    .invoke(c.getContentResolver(),Settings.Secure.getUriFor("doze_always_on"),false,observer,-1);
  }catch(Exception e){Log.e(TAG,"AOD setting observer failed",e);}
  handler.post(this::update);
 }
 private void update(){
  boolean asleep=sleeping||!power.isInteractive();
  if(asleep&&!registered&&proximity!=null){
   known=false;
   registered=manager.registerListener(this,proximity,SensorManager.SENSOR_DELAY_NORMAL,handler);
  }else if(!asleep&&registered){
   manager.unregisterListener(this,proximity);registered=false;known=false;near=false;nonuiNear=false;
  }
  boolean needMotion=asleep&&OplusAodGesture.aodEnabled();
  if(needMotion&&!motionRegistered&&motion!=null){
   motionAt=SystemClock.uptimeMillis();lastMotion=Float.NaN;
   motionRegistered=manager.registerListener(this,motion,SensorManager.SENSOR_DELAY_NORMAL,handler);
   Log.i(TAG,"AOD movement sensor registered="+motionRegistered);
  }else if(!needMotion&&motionRegistered){
   manager.unregisterListener(this,motion);motionRegistered=false;lastMotion=Float.NaN;
  }
 }
 public void onSensorChanged(SensorEvent e){
  if(e.values.length==0)return;
  if(e.sensor.getType()==OplusWakeHardware.MOVEMENT_TYPE){
   float raw=e.values[0];
   boolean moved=raw==2||raw==3;
   boolean changed=raw!=lastMotion;lastMotion=raw;
   if(motionRegistered&&moved&&changed&&SystemClock.uptimeMillis()-motionAt>500&&allowAodTap())
    OplusAodGesture.movement();
   return;
  }
  near=e.values[0]<Math.min(1f,Math.max(.1f,e.sensor.getMaximumRange()));known=true;
 }
 public void onAccuracyChanged(Sensor s,int a){}
}
