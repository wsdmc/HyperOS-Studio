package local.mio.wallet.system;
import android.app.AppOpsManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ApplicationInfo;
import android.os.Binder;
import android.os.Handler;
import android.os.Looper;
import android.os.UserHandle;
import android.util.Log;
import java.lang.reflect.Field;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
public final class RuntimePermissions {
 private static final String[] PACKAGES={"com.finshell.wallet","com.heytap.tas","com.unionpay.tsmservice","com.heytap.htms","com.oplus.eid"};
 private static final String EVENT="oplus.permission.OPLUS_COMPONENT_SAFE";
 private static final Set<String> ERRORS=new HashSet<>();
 private static boolean installed;
 private static void error(String key,Throwable e){synchronized(ERRORS){if(ERRORS.add(key))Log.e("CosWalletNative",key,e);}}
 public static void installFromAms(Object ams) {
  try {Field f=ams.getClass().getDeclaredField("mContext");f.setAccessible(true);install((Context)f.get(ams));}
  catch(ReflectiveOperationException|RuntimeException e){error("permission startup",e);}
 }
 private static synchronized void install(final Context c) {
  if(installed||android.os.Process.myUid()!=1000)return;
  final Handler h=new Handler(Looper.getMainLooper());
  final Runnable task=new Runnable(){public void run(){reconcile(c);}};
  BroadcastReceiver r=new BroadcastReceiver(){public void onReceive(Context context,Intent i){
   if(i.getData()!=null&&!Arrays.asList(PACKAGES).contains(i.getData().getSchemeSpecificPart()))return;
   h.removeCallbacks(task);h.postDelayed(task,1000);
  }};
  IntentFilter boot=new IntentFilter();boot.addAction(Intent.ACTION_BOOT_COMPLETED);boot.addAction(Intent.ACTION_USER_UNLOCKED);
  IntentFilter packages=new IntentFilter();packages.addAction(Intent.ACTION_PACKAGE_ADDED);packages.addAction(Intent.ACTION_PACKAGE_REPLACED);packages.addDataScheme("package");
  c.registerReceiver(r,boot,null,h,Context.RECEIVER_EXPORTED);c.registerReceiver(r,packages,null,h,Context.RECEIVER_EXPORTED);
  installed=true;h.postDelayed(task,20000);
 }
 public static void reconcile(Context context) {
  if(android.os.Process.myUid()!=1000)return;
  long token=Binder.clearCallingIdentity();
  try {
   UserHandle owner=(UserHandle)UserHandle.class.getMethod("of",int.class).invoke(null,0);
   Context c=(Context)Context.class.getMethod("createContextAsUser",UserHandle.class,int.class).invoke(context,owner,0);
   PackageManager pm=c.getPackageManager();AppOpsManager ops=c.getSystemService(AppOpsManager.class);
   int code=AppOpsManager.class.getField("OP_AUTO_START").getInt(null);
   Object name=AppOpsManager.class.getMethod("opToName",int.class).invoke(null,code);
   // Current framework declares OP_AUTO_START=10008; vendor opToName returns MIUIOP(number).
   boolean known=code==10008&&"MIUIOP(10008)".equals(name);
   if(!known)error("AUTO_START layout changed",new IllegalStateException(String.valueOf(name)));
   for(String pkg:PACKAGES) {
    ApplicationInfo app;try {app=pm.getApplicationInfo(pkg,0);}catch(PackageManager.NameNotFoundException e){continue;}
    if(known&&ops!=null)try {
     int mode=(Integer)AppOpsManager.class.getMethod("checkOpNoThrow",int.class,int.class,String.class).invoke(ops,code,app.uid,pkg);
     if(mode!=AppOpsManager.MODE_ALLOWED)AppOpsManager.class.getMethod("setMode",int.class,int.class,String.class,int.class).invoke(ops,code,app.uid,pkg,AppOpsManager.MODE_ALLOWED);
    }catch(ReflectiveOperationException|RuntimeException e){error("autostart "+pkg,e);}
    if(pkg.equals(PACKAGES[0])&&ops!=null)try {
     int lockCode=AppOpsManager.class.getField("OP_SHOW_WHEN_LOCKED").getInt(null);
     Object lockName=AppOpsManager.class.getMethod("opToName",int.class).invoke(null,lockCode);
     if(lockCode!=10020||!"MIUIOP(10020)".equals(lockName))throw new IllegalStateException("SHOW_WHEN_LOCKED layout changed");
     int lockMode=(Integer)AppOpsManager.class.getMethod("checkOpNoThrow",int.class,int.class,String.class).invoke(ops,lockCode,app.uid,pkg);
     if(lockMode!=AppOpsManager.MODE_ALLOWED)AppOpsManager.class.getMethod("setMode",int.class,int.class,String.class,int.class).invoke(ops,lockCode,app.uid,pkg,AppOpsManager.MODE_ALLOWED);
    }catch(ReflectiveOperationException|RuntimeException e){error("lockscreen "+pkg,e);}
    if(pkg.equals(PACKAGES[0])||pkg.equals(PACKAGES[1]))try {
     String[] requested=pm.getPackageInfo(pkg,PackageManager.GET_PERMISSIONS).requestedPermissions;
     if(requested!=null&&Arrays.asList(requested).contains(EVENT)&&pm.checkPermission(EVENT,pkg)!=PackageManager.PERMISSION_GRANTED)
      PackageManager.class.getMethod("grantRuntimePermission",String.class,String.class,UserHandle.class).invoke(pm,pkg,EVENT,owner);
    }catch(ReflectiveOperationException|PackageManager.NameNotFoundException|RuntimeException e){error("broadcast "+pkg,e);}
   }
  }catch(ReflectiveOperationException|RuntimeException e){error("permission reconcile",e);}
  finally {Binder.restoreCallingIdentity(token);}
 }
}
