package local.mio.wallet.system;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.ComponentName;
import android.util.Log;
public final class TsmBridge {
 public static boolean automatic(Intent i) {
  if(i==null || !"com.miui.intent.action.DOUBLE_CLICK".equals(i.getAction())) return false;
  String s=i.getStringExtra("event_source_type");
  return "com.miui.nfc.action.RF_ON".equals(s)||"com.miui.nfc.action.TRANSACTION".equals(s)||"com.miui.nfc.action.SMART_SELECT_CARD".equals(s);
 }
 public static void startActivity(Context c,Intent i) {
  if(automatic(i)&&(i.getPackage()==null||"com.miui.tsmclient".equals(i.getPackage())))return;
  c.startActivity(i);
 }
 public static void shortcut(Activity a) {
  try {
   if(automatic(a.getIntent())) {a.overridePendingTransition(0,0);a.finish();a.overridePendingTransition(0,0);return;}
   Intent i=new Intent().setComponent(new ComponentName("com.finshell.wallet","com.nearme.pay.business.cardpackage.ui.CardPackageActivity"));
   i.putExtra("local.mio.coloroswalletcompat.extra.LOCKSCREEN_SESSION",true).addFlags(0x00080000);
   a.startActivity(i);a.finish();
  } catch(RuntimeException e) {Log.e("CosWalletNative","Wallet shortcut unavailable",e);}
 }
}
