"""Run the real Java helper against tiny Android stubs for event-order regressions."""
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).parent / "src/FodEvents.java"
STUBS = {
    "android/content/Context.java": """package android.content;
public class Context {
 public static final int RECEIVER_EXPORTED=2; public BroadcastReceiver receiver;
 public void registerReceiver(BroadcastReceiver r,IntentFilter f,String p,android.os.Handler h,int flags){receiver=r;}
}""",
    "android/content/BroadcastReceiver.java": """package android.content;
public abstract class BroadcastReceiver { public abstract void onReceive(Context c,Intent i); }""",
    "android/content/Intent.java": """package android.content;
public class Intent { private final String action; public Intent(String a){action=a;} public String getAction(){return action;} }""",
    "android/content/IntentFilter.java": "package android.content; public class IntentFilter {public void addAction(String a){}}",
    "android/os/Looper.java": "package android.os; public class Looper {public static Looper getMainLooper(){return new Looper();}}",
    "android/os/SystemClock.java": "package android.os; public class SystemClock {public static long uptimeMillis(){return 10000;}}",
    "android/os/Handler.java": """package android.os;
public class Handler {
 public Runnable pending; public long delay;
 public Handler(){} public Handler(Looper l){}
 public boolean hasCallbacks(Runnable r){return pending==r;}
 public void removeCallbacks(Runnable r){if(pending==r)pending=null;}
 public boolean postDelayed(Runnable r,long d){pending=r;delay=d;return true;}
}""",
    "android/view/MotionEvent.java": """package android.view;
public class MotionEvent {
 public static final int ACTION_DOWN=0,ACTION_UP=1,ACTION_MOVE=2,ACTION_CANCEL=3;
 private final int action; public MotionEvent(int a){action=a;}
 public int getActionMasked(){return action;} public long getEventTime(){return 9000;}
}""",
    "android/util/Log.java": """package android.util;
public class Log {
 public static int i(String t,String m){return 0;}
 public static int w(String t,String m,Throwable e){throw new AssertionError(m,e);}
 public static int e(String t,String m,Throwable e){throw new AssertionError(m,e);}
}""",
    "LifetimeRegression.java": """import com.android.romcompat.FodEvents;
import android.content.*; import android.os.*; import android.view.*;
public class LifetimeRegression {
 static class Quick {Handler mHandler=new Handler(); Runnable mShowRunnable=()->{}; boolean mShowed; int dismisses; void dismiss(int reason){dismisses++;}}
 static class Icon {Quick mMiuiGxzwQuickOpenView=new Quick(); boolean isCatchDownEvent;}
 static class Manager {
  Context mContext=new Context(); Icon mMiuiGxzwIconView=new Icon(); boolean mShowed=false; String calls="";
  void onFpsPointerUp(){calls+="U";} void onFpsPointerDown(){calls+="D";}
 }
 static void check(boolean b,String reason){if(!b)throw new AssertionError(reason);}
 static void hardware(Manager m,boolean down){m.mContext.receiver.onReceive(m.mContext,new Intent("com.sysuifpfix.action.FINGERPRINT_"+(down?"DOWN":"UP")));}
 public static void main(String[] args){
  Manager m=new Manager(); Icon i=m.mMiuiGxzwIconView; Quick q=i.mMiuiGxzwQuickOpenView; FodEvents.attach(m);
  hardware(m,true);
  check(m.calls.equals("UD") && i.isCatchDownEvent,"LSP DOWN order must work even while manager.mShowed is false");
  check(!FodEvents.allowQuickOpen(q),"FOD-only input without a real pointer cannot authorize quick-open");
  FodEvents.pointer(i,new MotionEvent(MotionEvent.ACTION_DOWN));
  hardware(m,false);
  check(FodEvents.allowQuickOpen(q),"Leaving the FOD area must not end the live screen gesture");
  q.mShowed=true;q.mHandler.pending=q.mShowRunnable;FodEvents.reschedule(m);
  check(q.mHandler.pending==q.mShowRunnable && q.mHandler.delay==350,"Keep the reference 350ms schedule");
  FodEvents.pointer(i,new MotionEvent(MotionEvent.ACTION_UP));
  check(!FodEvents.allowQuickOpen(q),"Real UP must prevent a stale panel");
  FodEvents.pointer(i,new MotionEvent(MotionEvent.ACTION_DOWN));
  FodEvents.pointer(i,new MotionEvent(MotionEvent.ACTION_CANCEL));
  check(!FodEvents.allowQuickOpen(q),"Real pointer CANCEL must prevent a stale panel");
  System.out.println("PASS: LSP DOWN order, FOD-only rejection, area-UP while pointer held, 350ms, real UP, CANCEL");
 }
}""",
}


class Lifetime(unittest.TestCase):
    def test_actual_helper_event_sequences(self):
        with tempfile.TemporaryDirectory(prefix="fod-lifetime-test-") as temporary:
            root = Path(temporary)
            paths = []
            for name, text in STUBS.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                paths.append(path)
            subprocess.run(["javac", "--release", "8", "-d", str(root), str(SOURCE),
                            *map(str, paths)], check=True, capture_output=True, text=True)
            result = subprocess.run(["java", "-cp", str(root), "LifetimeRegression"],
                                    check=True, capture_output=True, text=True)
            self.assertIn("PASS:", result.stdout)
            print(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
