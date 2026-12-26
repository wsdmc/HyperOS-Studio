package android.content;
import android.database.ContentObserver;
import android.net.Uri;
public final class ContentResolver {
    public volatile ContentObserver observer;public volatile int user=-1;
    public void registerContentObserver(Uri uri,boolean descendants,ContentObserver value,int numericUser){observer=value;user=numericUser;}
    public void unregisterContentObserver(ContentObserver value){if(observer==value)observer=null;}
    public void changed(){ContentObserver value=observer;if(value!=null)value.onChange(false);}
}
