package local.mio.wallet.system;
public final class FragmentAlias {
 public static String map(String name) {
  return "com.android.settings.nfc.PaymentSettings".equals(name)?"com.android.settings.nfc.DefaultPaymentSettings":name;
 }
}
