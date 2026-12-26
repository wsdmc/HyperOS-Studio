package android.content;
import android.database.ContentObserver;
import android.net.Uri;
public final class ContentResolver {
    public ContentObserver observer,lastClosed;
    public int user=-1,registrations,unregistrations;
    public boolean failUnregister;
    public void registerContentObserver(Uri uri,boolean descendants,ContentObserver value,int userId) {
        assert !descendants && userId>=0;observer=value;user=userId;++registrations;
    }
    public void unregisterContentObserver(ContentObserver value) {
        if (failUnregister) throw new IllegalStateException("test unregister failure");
        assert observer==value;lastClosed=value;observer=null;++unregistrations;
    }
}
