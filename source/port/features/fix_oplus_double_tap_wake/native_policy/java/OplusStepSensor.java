package com.android.internal.oplus;
import android.hardware.*;
public final class OplusStepSensor {
 private OplusStepSensor(){}
 public static Sensor select(SensorManager manager,int type,boolean wakeup){return manager.getDefaultSensor(Sensor.TYPE_STEP_DETECTOR,false);}
}
