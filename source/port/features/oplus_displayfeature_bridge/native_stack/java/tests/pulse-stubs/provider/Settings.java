package android.provider;
import android.content.ContentResolver;
import android.net.Uri;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
public final class Settings {
    public static final class Secure {
        public static final Map<Integer,String> values=new ConcurrentHashMap<>();
        public static int writes;
        public static String getStringForUser(ContentResolver resolver,String key,int user) {return values.get(user);}
        public static boolean putStringForUser(ContentResolver resolver,String key,String value,int user) {++writes;values.put(user,value);return true;}
        public static Uri getUriFor(String key) {return new Uri("content://settings/secure/"+key);}
    }
}
