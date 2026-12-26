package com.android.romcompat;
import android.app.NotificationChannel;
import android.content.Context;
import android.util.Log;
import java.lang.reflect.*;
/** ROM-owned equivalent of OP13HyperOSFix notification settings; no hook runtime. */
public final class NotificationSettings {
    private static Object call(Object obj,String name,Object...args) throws Exception {
        for(Class<?> c=obj.getClass();c!=null;c=c.getSuperclass())
            for(Method m:c.getDeclaredMethods())
                if(m.getName().equals(name)&&m.getParameterTypes().length==args.length) {
                    try {m.setAccessible(true);return m.invoke(obj,args);}
                    catch(IllegalArgumentException ignored) {}
                }
        throw new NoSuchMethodException(name);
    }
    private static Object callOptional(Object obj,String name,Object...args) {
        if(obj==null)return null;
        try{return call(obj,name,args);}catch(Exception ignored){return null;}
    }
    private static Object get(Object obj,String name)throws Exception {
        for(Class<?> c=obj.getClass();c!=null;c=c.getSuperclass())
            try{Field f=c.getDeclaredField(name);f.setAccessible(true);return f.get(obj);}
            catch(NoSuchFieldException ignored){}
        throw new NoSuchFieldException(name);
    }
    private static Object getByNameOrUniqueType(Object obj,String name,Class<?> expectedType)throws Exception {
        try{return get(obj,name);}catch(NoSuchFieldException e){
            Field found=null;
            for(Class<?> c=obj.getClass();c!=null;c=c.getSuperclass())
                for(Field f:c.getDeclaredFields())
                    if(expectedType.isAssignableFrom(f.getType())){
                        if(found!=null)throw e;
                        found=f;
                    }
            if(found==null)throw e;
            found.setAccessible(true);
            return found.get(obj);
        }
    }
    private static Object getOptional(Object obj,String name) {
        if(obj==null)return null;
        try{return get(obj,name);}catch(Exception ignored){return null;}
    }
    private static void set(Object obj,String name,Object value)throws Exception {
        for(Class<?> c=obj.getClass();c!=null;c=c.getSuperclass())
            try{Field f=c.getDeclaredField(name);f.setAccessible(true);f.set(obj,value);return;}
            catch(NoSuchFieldException ignored){}
        throw new NoSuchFieldException(name);
    }
    private static void setOptional(Object obj,String name,Object value) {
        if(obj==null)return;
        try{set(obj,name,value);}catch(Exception ignored){}
    }
    public static boolean visible(Object fragment,Object preference,boolean value) {
        if(preference==null)return value;
        try {
            NotificationChannel channel=(NotificationChannel)getByNameOrUniqueType(fragment,"mChannel",NotificationChannel.class);
            if(channel==null||!Boolean.TRUE.equals(call(fragment,"isChannelConfigurable",channel)))return value;
            String k=(String)call(preference,"getKey");
            if("importance".equals(k)&&!Boolean.TRUE.equals(call(fragment,"isChannelBlockable",channel)))return value;
            return value||"importance".equals(k)||"badge".equals(k)||"setting_badge".equals(k)||"allow_keyguard".equals(k);
        }catch(Exception e){return value;}
    }
    public static void iconCount(Object fragment) {
        try {
            Object pref=get(fragment,"mShowNotificationIconCount");
            if(pref==null)return;
            Context context=(Context)call(fragment,"getContext");
            String[] old=(String[])get(fragment,"mShowNotificationEntries");
            String[] labels=new String[7],values=new String[7];
            int resource=context.getResources().getIdentifier("display_notification_icon_3","string",context.getPackageName());
            for(int i=0;i<7;i++){
                values[i]=Integer.toString(i);
                labels[i]=i==0&&old!=null&&old.length>0?old[0]:
                    resource!=0?context.getString(resource,i):values[i];
            }
            set(fragment,"mShowNotificationEntries",labels);
            call(pref,"setEntries",(Object)labels);
            call(pref,"setEntryValues",(Object)values);
            call(fragment,"updateShowNotificationIconCount");
        }catch(Exception e){Log.e("RomNotifications","icon count",e);}
    }
    private static int resolveImportanceIndex(Object pref,Object fragment,NotificationChannel channel)throws Exception {
        int imp=channel.getImportance();
        if(imp<=0){
            Object backup=getOptional(fragment,"mBackupImportance");
            int b=backup instanceof Number?((Number)backup).intValue():0;
            imp=b>0?b:2;
        }
        int idx=((Number)call(pref,"findIndexOfValue",Integer.toString(imp))).intValue();
        if(idx>=0)return idx;
        String[] fallbacks=imp>=4?new String[]{"4","3","2","1"}:new String[]{"2","3","4","1"};
        for(String candidate:fallbacks){
            idx=((Number)call(pref,"findIndexOfValue",candidate)).intValue();
            if(idx>=0)return idx;
        }
        Object entries=callOptional(pref,"getEntryValues");
        return entries instanceof CharSequence[]&&((CharSequence[])entries).length>0?0:-1;
    }
    public static void channel(final Object fragment) {
        try {
            final NotificationChannel channel=(NotificationChannel)getByNameOrUniqueType(fragment,"mChannel",NotificationChannel.class);
            if(channel==null||!Boolean.TRUE.equals(call(fragment,"isChannelConfigurable",channel)))return;
            bind(fragment,"importance",channel,new Change(){
                public boolean apply(Object v)throws Exception{
                    NotificationChannel current=(NotificationChannel)getByNameOrUniqueType(fragment,"mChannel",NotificationChannel.class);
                    if(current==null)return false;
                    Object impPref=getOptional(fragment,"mImportance");
                    if(impPref!=null&&Boolean.FALSE.equals(callOptional(impPref,"isEnabled")))return false;
                    if(current.getImportance()==0||Boolean.TRUE.equals(callOptional(fragment,"isChannelBlocked",current)))return false;
                    int n=Integer.parseInt(String.valueOf(v));
                    if(n<0||n>5)return false;
                    if(n==current.getImportance())return true;
                    if(!Boolean.TRUE.equals(call(fragment,"isChannelBlockable",current))&&n<current.getImportance())return false;
                    current.setImportance(n);
                    NotificationChannel.class.getDeclaredMethod("lockFields",int.class).invoke(current,4);
                    boolean ok=persist(fragment,current);
                    if(n>0){
                        setOptional(fragment,"mBackupImportance",n);
                    }else{
                        Object block=getOptional(fragment,"mBlock");
                        if(block!=null)callOptional(block,"setChecked",false);
                        callOptional(fragment,"updateDependents",true);
                    }
                    return ok;
                }});
            bind(fragment,"setting_badge",channel.canShowBadge(),new Change(){
                public boolean apply(Object v)throws Exception{
                    NotificationChannel current=(NotificationChannel)getByNameOrUniqueType(fragment,"mChannel",NotificationChannel.class);
                    if(current==null)return false;
                    boolean badge=Boolean.TRUE.equals(v);
                    if(badge==current.canShowBadge())return true;
                    current.setShowBadge(badge);
                    return persist(fragment,current);
                }});
            bind(fragment,"allow_keyguard",channel.getLockscreenVisibility()!=-1,new Change(){
                public boolean apply(Object v)throws Exception{
                    NotificationChannel current=(NotificationChannel)getByNameOrUniqueType(fragment,"mChannel",NotificationChannel.class);
                    if(current==null)return false;
                    int vis=Boolean.TRUE.equals(v)?0:-1;
                    if(vis==current.getLockscreenVisibility())return true;
                    current.setLockscreenVisibility(vis);
                    NotificationChannel.class.getDeclaredMethod("lockFields",int.class).invoke(current,2);
                    return persist(fragment,current);
                }});
        }catch(Exception e){Log.e("RomNotifications","channel settings",e);}
    }
    private interface Change {boolean apply(Object value)throws Exception;}
    private static void bind(final Object fragment,String key,Object value,final Change change)throws Exception{
        final Object pref=call(fragment,"findPreference",key);
        if(pref==null)return;
        if("importance".equals(key)){
            setOptional(fragment,"mImportance",pref);
            int index=resolveImportanceIndex(pref,fragment,(NotificationChannel)value);
            if(index>=0)call(pref,"setValueIndex",index);
        }else {setOptional(fragment,"setting_badge".equals(key)?"mBadge":"mAllowKeyguard",pref);call(pref,"setChecked",value);}
        ClassLoader loader=fragment.getClass().getClassLoader();
        Class<?> listener=Class.forName("androidx.preference.Preference$OnPreferenceChangeListener",false,loader);
        Object proxy=Proxy.newProxyInstance(loader,new Class<?>[]{listener},new InvocationHandler(){
            public Object invoke(Object proxy,Method method,Object[] args)throws Throwable{
                if(method.getName().equals("onPreferenceChange")){
                    try {return change.apply(args[1]);}
                    catch(Exception e){Log.e("RomNotifications","save channel",e);return false;}
                }
                if(method.getName().equals("hashCode"))return System.identityHashCode(proxy);
                if(method.getName().equals("equals"))return proxy==args[0];
                return "RomNotificationListener";
            }
        });
        call(pref,"setOnPreferenceChangeListener",proxy);
    }
    private static boolean persist(Object fragment,NotificationChannel channel)throws Exception{
        Object backend=get(fragment,"mBackend");
        call(backend,"updateChannel",get(fragment,"mPkg"),get(fragment,"mUid"),channel);
        return true;
    }
}
