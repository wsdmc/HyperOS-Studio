package local.mio.wallet.system;
import android.content.Context;
public final class EidDeclaration {
 public static boolean bypass(String service) {
  if(!"vendor.oplus.hardware.eid.IEidDevice/default".equals(service))return false;
  try {
   Context c=(Context)Class.forName("android.app.ActivityThread").getMethod("currentApplication").invoke(null);
   return c!=null&&"com.oplus.eid".equals(c.getPackageName());
  }catch(ReflectiveOperationException|RuntimeException e){return false;}
 }
}
