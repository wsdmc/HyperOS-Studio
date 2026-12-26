package android.provider;
import android.content.ContentResolver;
import android.net.Uri;
import java.util.concurrent.ConcurrentHashMap;
public final class Settings {
    private Settings(){}
    public static final class Secure {
        private Secure(){}
        public static final ConcurrentHashMap<Integer,String> values=new ConcurrentHashMap<>();
        public static Uri getUriFor(String key){return new Uri(key);}
        public static String getStringForUser(ContentResolver resolver,String key,int user){return values.get(user);}
    }
}
