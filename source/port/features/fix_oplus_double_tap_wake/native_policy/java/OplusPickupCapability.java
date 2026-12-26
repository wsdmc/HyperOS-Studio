package com.android.internal.oplus;
import android.content.Context;
import android.hardware.SensorManager;
/** Exposes the device capability; the Xiaomi user switch still controls pickup. */
public final class OplusPickupCapability {
 private OplusPickupCapability(){}
 public static boolean supported(Context context){
  if(context==null)return false;
  SensorManager manager=context.getSystemService(SensorManager.class);
  return manager!=null&&manager.getDefaultSensor(OplusWakeHardware.PICKUP_TYPE,true)!=null;
 }
}
