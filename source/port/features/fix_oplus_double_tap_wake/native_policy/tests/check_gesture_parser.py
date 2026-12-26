#!/usr/bin/env python3
"""Exercise the compiled coordinate parser against delimiter formats."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
SOURCE = """import java.lang.reflect.*;
public class CheckGestureParser {
 public static void main(String[] args)throws Exception {
  Method method=Class.forName("com.android.server.policy.oplus.OplusWakePolicy").getDeclaredMethod("gestureType",String.class);
  method.setAccessible(true);
  String[] cases={"1,100:200,300:400","1 100 200","1\\t100\\t200","1:100:200"," \\n16,10:20\\n","16\\n10:20","1",null};
  int[] expected={1,1,1,1,16,16,1,-1};
  for(int i=0;i<cases.length;i++)
   if(((Integer)method.invoke(null,cases[i]))!=expected[i])throw new AssertionError("format "+i);
  for(String bad:new String[]{"","bogus","1s100"}) {
   try {method.invoke(null,bad);throw new AssertionError("accepted invalid: "+bad);}
   catch(InvocationTargetException e){if(!(e.getCause() instanceof NumberFormatException))throw e;}
  }
  System.out.println("8 coordinate formats and 3 malformed inputs passed");
 }
}
"""
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build",type=Path,required=True)
    parser.add_argument("--android-jar",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="native-gesture-check-") as temp:
        base=Path(temp);source=base/"CheckGestureParser.java";source.write_text(SOURCE)
        payload=args.build/"helper-classes.jar"
        subprocess.run(["javac","--release","8","-d",str(base),str(source)],check=True)
        done=subprocess.run(["java","-cp",str(base)+":"+str(payload)+":"+str(args.android_jar),
                             "CheckGestureParser"],check=True,capture_output=True,text=True)
        result={"exit_code":0,"coordinate_formats":8,"malformed_inputs":3,
                "compiled_payload":True,"output":done.stdout.strip()}
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(result,indent=2)+"\n");print(json.dumps(result))
if __name__=="__main__":main()
