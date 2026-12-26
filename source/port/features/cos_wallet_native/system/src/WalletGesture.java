package local.mio.wallet.system;
import android.content.Context;
import android.content.Intent;
import android.content.ComponentName;
import android.app.role.RoleManager;
import android.util.Log;
import java.lang.reflect.Field;
public final class WalletGesture {
 public static boolean launch(Context c) {
  try {
   int user=(Integer)Context.class.getMethod("getUserId").invoke(c);
   if(user!=0)return false;
   int foreground=(Integer)Class.forName("android.app.ActivityManager").getMethod("getCurrentUser").invoke(null);
   if(foreground!=0)return false;
   RoleManager role=c.getSystemService(RoleManager.class);
   if(role==null||!role.isRoleAvailable("android.app.role.WALLET")||!((java.util.List<?>)RoleManager.class.getMethod("getRoleHolders",String.class).invoke(role,"android.app.role.WALLET")).contains("com.finshell.wallet"))return false;
   Intent i=new Intent("finshell.wallet.intent.action.OPEN").setComponent(new ComponentName("com.finshell.wallet","com.nearme.wallet.nfc.ui.NfcConsumeActivity"));
   if(i.resolveActivity(c.getPackageManager())==null)return false;
   i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK|Intent.FLAG_ACTIVITY_SINGLE_TOP|Intent.FLAG_ACTIVITY_CLEAR_TOP|0x00080000);
   i.putExtra("local.mio.coloroswalletcompat.extra.LOCKSCREEN_SESSION",true);
   c.startActivity(i);return true;
  }catch(ReflectiveOperationException|RuntimeException e){Log.e("CosWalletNative","Wallet gesture unavailable",e);return false;}
 }
 public static boolean launchFromController(Object controller) {
  try {Field f=controller.getClass().getDeclaredField("mContext");f.setAccessible(true);return launch((Context)f.get(controller));}
  catch(ReflectiveOperationException|RuntimeException e){Log.e("CosWalletNative","Wallet controller unavailable",e);return false;}
 }
}
