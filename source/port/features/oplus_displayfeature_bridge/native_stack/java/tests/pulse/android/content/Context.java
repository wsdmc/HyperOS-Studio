package android.content;
public class Context {
    public final ContentResolver resolver=new ContentResolver();
    public ContentResolver getContentResolver(){return resolver;}
    public static Context implementation(){return new ContextImpl();}
}
final class ContextImpl extends Context {
    @Override public ContentResolver getContentResolver(){return resolver;}
}
