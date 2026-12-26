package com.android.internal.oplus;
import android.os.*;
import android.util.Log;
import java.io.IOException;
/** Feature 217 describes full-screen AOD mode; actual brightness stays in OEM HAL. */
public final class OplusAodPanelBridge {
 private static final String DESC="vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature";
 private static final HandlerThread THREAD=new HandlerThread("OplusFullAod");
 private static final Handler HANDLER;
 static {THREAD.start();HANDLER=new Handler(THREAD.getLooper());}
 private static IBinder service;private static boolean checked,supported;
 private static int last=-1,desired,retries;
 private static final Runnable UPDATE=OplusAodPanelBridge::apply;
 private OplusAodPanelBridge(){}
 public static void setEnabled(boolean enabled){
  HANDLER.post(()->{
   int target=enabled?4:0;
   if(desired!=target)retries=0;
   desired=target;HANDLER.removeCallbacks(UPDATE);HANDLER.post(UPDATE);
  });
 }
 private static void retry(){if(retries++<4){HANDLER.removeCallbacks(UPDATE);HANDLER.postDelayed(UPDATE,1500);}}
 private static void reset(){service=null;checked=false;supported=false;last=-1;}
 private static int get(IBinder b)throws Exception {
  Parcel p=Parcel.obtain(),r=Parcel.obtain();
  try{p.writeInterfaceToken(DESC);p.writeInt(217);p.writeInt(1);
   if(!b.transact(1,p,r,0))throw new IOException("getFeature unsupported");
   r.readException();int result=r.readInt();int[] a=new int[1];r.readIntArray(a);
   if(result!=0)throw new IOException("getFeature result="+result);return a[0];
  }finally{p.recycle();r.recycle();}
 }
 private static void apply(){
  try{
   if(service==null||!service.isBinderAlive()){
    reset();service=(IBinder)Class.forName("android.os.ServiceManager").getMethod("checkService",String.class).invoke(null,DESC+"/default");
    if(service==null){retry();return;}
    final IBinder connected=service;
    service.linkToDeath(()->HANDLER.post(()->{
     if(service!=connected)return;
     reset();retries=0;HANDLER.post(UPDATE);
    }),0);
   }
   if(!checked){supported=(get(service)&4)!=0;checked=true;Log.i("OplusFullAod","feature217 supported="+supported);}
   if(!supported||last==desired)return;
   int target=desired;
   Parcel p=Parcel.obtain(),r=Parcel.obtain();
   try{p.writeInterfaceToken(DESC);p.writeInt(217);p.writeIntArray(new int[]{target});
    if(!service.transact(2,p,r,0))throw new IOException("setFeature unsupported");
    r.readException();int result=r.readInt();if(result!=0)throw new IOException("setFeature result="+result);
    last=target;retries=0;Log.i("OplusFullAod","mode="+target);
   }finally{p.recycle();r.recycle();}
  }catch(Exception e){reset();Log.e("OplusFullAod","panel update failed",e);retry();}
 }
}
