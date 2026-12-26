#!/usr/bin/env python3
"""Exercise compiled sensor adaptation with synthetic framework events on the host."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

SENSOR = """package android.hardware;
public class Sensor {
 public static final int TYPE_PROXIMITY=8, TYPE_STEP_DETECTOR=18;
 private final int type; private final String name;
 public Sensor(int t,String n){type=t;name=n;}
 public int getType(){return type;} public String getName(){return name;}
}
"""
EVENT = """package android.hardware;
public class SensorEvent {
 public final Sensor sensor; public final float[] values;
 public SensorEvent(Sensor s,float[] v){sensor=s;values=v;}
}
"""
MANAGER = """package android.hardware;
public class SensorManager {
 public int type; public boolean wakeup;
 public Sensor getDefaultSensor(int t,boolean w){type=t;wakeup=w;return new Sensor(t,"target");}
}
"""
CHECK = """import android.hardware.*;
import com.android.internal.oplus.*;
public class CheckSensorEvents {
 static void require(boolean v,String message){if(!v)throw new AssertionError(message);}
 static void event(int type,float input,float expected){
  float[] shared={input,42f,-7f};
  SensorEvent event=new SensorEvent(new Sensor(type,"real"),shared);
  float[] converted=OplusSensorCompat.values(event);
  require(converted[0]==expected,"semantic value");
  require(shared[0]==input && shared[1]==42 && shared[2]==-7,"shared event mutated");
  require(converted[1]==42 && converted[2]==-7,"trailing metadata changed");
  if(input!=expected)require(converted!=shared,"converted event reused pooled array");
 }
 public static void main(String[] args){
  int pickup=Integer.parseInt(args[0]),movement=Integer.parseInt(args[1]);
  event(pickup,0,1);event(pickup,1,0);event(pickup,9,9);
  event(movement,1,2);event(movement,2,1);event(movement,9,9);
  event(8,0,1);event(8,5,0);event(1,3,3);
  SensorManager manager=new SensorManager();
  OplusSensorCompat.pickup(manager,123,false);
  require(manager.type==pickup && manager.wakeup,"pickup selection");
  require(OplusSensorCompat.pickupName("xiaomi","target",true),"selected pickup name rejected");
  require(!OplusSensorCompat.pickupName("xiaomi","unrelated",true),"unrelated sensor accepted");
  OplusSensorCompat.movement(manager,123,false);
  require(manager.type==movement && manager.wakeup,"movement selection");
  OplusSensorCompat.pocket(manager,123,false);
  require(manager.type==8 && manager.wakeup,"proximity selection");
  OplusStepSensor.select(manager,123,true);
  require(manager.type==18 && !manager.wakeup,"step detector selection");
  System.out.println("9 event scenarios and 6 selection checks passed");
 }
}
"""

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build",type=Path,required=True)
    parser.add_argument("--android-jar",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    args=parser.parse_args()
    hardware=json.loads((args.build/"hardware.json").read_text())
    with tempfile.TemporaryDirectory(prefix="native-sensor-check-") as temp:
        base=Path(temp)
        sources=[]
        for name,text in {"android/hardware/Sensor.java":SENSOR,
                          "android/hardware/SensorEvent.java":EVENT,
                          "android/hardware/SensorManager.java":MANAGER,
                          "CheckSensorEvents.java":CHECK}.items():
            path=base/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text)
            sources.append(str(path))
        payload=args.build/"helper-classes.jar"
        compile_command=["javac","--release","8","-cp",str(payload)+":"+str(args.android_jar),
                         "-d",str(base)]+sources
        subprocess.run(compile_command,check=True)
        run_command=["java","-cp",str(base)+":"+str(payload)+":"+str(args.android_jar),
                     "CheckSensorEvents",str(hardware["PICKUP_TYPE"]),str(hardware["MOVEMENT_TYPE"])]
        completed=subprocess.run(run_command,check=True,text=True,capture_output=True)
        result={"exit_code":0,"event_scenarios":9,"selection_checks":6,
                "uses_compiled_payload":True,"scope":"host Android stubs; not hardware or ART",
                "output":completed.stdout.strip()}
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result))
if __name__=="__main__":main()
