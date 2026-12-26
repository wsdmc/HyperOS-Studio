package android.database;
import android.net.Uri;
import android.os.Handler;
public abstract class ContentObserver {
    public ContentObserver(Handler ignored) {}
    public void onChange(boolean selfChange) {}
    public void onChange(boolean selfChange,Uri uri) {onChange(selfChange);}
    public void onChange(boolean selfChange,Uri uri,int flags) {onChange(selfChange,uri);}
}
