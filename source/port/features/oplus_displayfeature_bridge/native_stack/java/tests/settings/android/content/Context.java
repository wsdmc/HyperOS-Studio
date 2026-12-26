package android.content;
public class Context {public volatile int user;private final ContentResolver resolver=new ContentResolver();public Context(int u){user=u;}public int getUserId(){return user;}public ContentResolver getContentResolver(){return resolver;}}
