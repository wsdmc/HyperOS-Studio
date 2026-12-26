package research.flicker.settings;

import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.IdentityHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;

/** Settings-process UI only. No runtime/worker/native dependency or default write.
 * Exact current target API contracts are checked by the isolated patch generator.
 */
public final class FlickerSettingsPage {
    public static final String KEY="display_single_pulse_eyeprotection_switch";
    public static final int VISIBLE_MASK=7; // User-confirmed three choices; static flag is not a UI observation
    private static final String TITLE="\u4f4e\u9891\u95ea\u6a21\u5f0f";
    private static final String BRIGHT="\u660e\u7738\u4f4e\u9891\u95ea";
    private static final String CLASSIC="\u7ecf\u5178\u4f4e\u9891\u95ea";
    private static final String FULL="\u5168\u4eae\u5ea6\u4f4e\u9891\u95ea";
    private static final IdentityHashMap<Object,Binding> BINDINGS=new IdentityHashMap<>();
    private FlickerSettingsPage() {}
    private static Object call(Object target,String name,Class<?>[] types,Object... args) throws ReflectiveOperationException {
        return target.getClass().getMethod(name,types).invoke(target,args);
    }
    /** Called only by the actual fragment's onResume, on its UI thread. */
    public static void prepare(Object fragment) {
        pause(fragment);
        try {new Binding(fragment).close();}
        catch (ReflectiveOperationException | RuntimeException | LinkageError error) { /* No source enabled. */ }
    }
    public static void resume(Object fragment) {
        pause(fragment);Binding binding=null;
        try {
            binding=new Binding(fragment);BINDINGS.put(fragment,binding);binding.read();
        } catch (ReflectiveOperationException | RuntimeException | LinkageError error) {
            if (binding!=null) binding.close();BINDINGS.remove(fragment);
        }
    }
    public static void pause(Object fragment) {Binding binding=BINDINGS.remove(fragment);if(binding!=null)binding.close();}
    private static final class Binding {
        final Thread uiThread=Thread.currentThread();
        final Object context,resolver,preference,handler;
        final Method post,get,put,contextUser;
        final int user;
        final ExecutorService io=Executors.newSingleThreadExecutor(task -> {
            Thread t=new Thread(task,"flicker-settings-page-io");t.setDaemon(true);return t;
        });
        volatile boolean active=true;
        boolean loaded;
        long generation;
        Binding(Object fragment) throws ReflectiveOperationException {
            Object screen=call(fragment,"getPreferenceScreen",new Class<?>[0]);
            if(screen==null)throw new IllegalStateException("no preference screen");
            context=call(screen,"getContext",new Class<?>[0]);
            Class<?> ctx=Class.forName("android.content.Context");
            contextUser=ctx.getMethod("getUserId");user=(Integer)contextUser.invoke(context);
            if(user<0)throw new IllegalStateException("numeric UI context user required");
            resolver=ctx.getMethod("getContentResolver").invoke(context);
            Class<?> secure=Class.forName("android.provider.Settings$Secure"),cr=Class.forName("android.content.ContentResolver");
            get=secure.getMethod("getStringForUser",cr,String.class,Integer.TYPE);
            put=secure.getMethod("putStringForUser",cr,String.class,String.class,Integer.TYPE);
            Class<?> looper=Class.forName("android.os.Looper"),h=Class.forName("android.os.Handler");
            Object main=looper.getMethod("getMainLooper").invoke(null);
            handler=h.getConstructor(looper).newInstance(main);post=h.getMethod("post",Runnable.class);
            Class<?> pref=Class.forName("androidx.preference.Preference"),list=Class.forName("androidx.preference.ListPreference");
            Object found=call(screen,"findPreference",new Class<?>[]{CharSequence.class},KEY);
            boolean fresh=found==null;
            preference=fresh?list.getConstructor(ctx).newInstance(context):found;
            if(!list.isInstance(preference))throw new IllegalStateException("key has incompatible preference type");
            // No persistence or navigation intent: this ListPreference opens the existing stock dialog.
            call(preference,"setPersistent",new Class<?>[]{Boolean.TYPE},false);
            call(preference,"setKey",new Class<?>[]{String.class},KEY);
            call(preference,"setTitle",new Class<?>[]{CharSequence.class},TITLE);
            call(preference,"setDialogTitle",new Class<?>[]{CharSequence.class},TITLE);
            call(preference,"setEntries",new Class<?>[]{CharSequence[].class},(Object)new CharSequence[]{BRIGHT,CLASSIC,FULL});
            call(preference,"setEntryValues",new Class<?>[]{CharSequence[].class},(Object)new CharSequence[]{"1","0","2"});
            setEnabled(false);
            call(preference,"setSummary",new Class<?>[]{CharSequence.class},"\u6b63\u5728\u8bfb\u53d6");
            Class<?> listener=Class.forName("androidx.preference.Preference$OnPreferenceChangeListener");
            Object callback=Proxy.newProxyInstance(listener.getClassLoader(),new Class<?>[]{listener},(proxy,method,args)-> {
                if(method.getName().equals("onPreferenceChange")) {choose(args[1]);return false;}
                if(method.getName().equals("hashCode"))return System.identityHashCode(proxy);
                if(method.getName().equals("equals"))return proxy==args[0];
                return "FlickerSettingsChangeListener";
            });
            try {
                call(preference,"setOnPreferenceChangeListener",new Class<?>[]{listener},callback);
                if(fresh) {
                    Object anchor=call(screen,"findPreference",new Class<?>[]{CharSequence.class},"dc_light");
                    Object parent=anchor==null?screen:call(anchor,"getParent",new Class<?>[0]);
                    if(parent==null)parent=screen;
                    int order=anchor==null?Integer.MAX_VALUE-1:(Integer)call(anchor,"getOrder",new Class<?>[0]);
                    call(preference,"setOrder",new Class<?>[]{Integer.TYPE},order);
                    if(!(Boolean)call(parent,"addPreference",new Class<?>[]{pref},preference))throw new IllegalStateException("preference insertion failed");
                }
            } catch(ReflectiveOperationException|RuntimeException|LinkageError error) {close();throw error;}
        }
        void own() {if(Thread.currentThread()!=uiThread)throw new IllegalStateException("UI thread required");}
        boolean currentUser() throws ReflectiveOperationException {return (Integer)contextUser.invoke(context)==user;}
        void setEnabled(boolean value) throws ReflectiveOperationException {call(preference,"setEnabled",new Class<?>[]{Boolean.TYPE},value);}
        void deliver(Runnable action) {
            try {post.invoke(handler,(Runnable)()-> {if(active)action.run();});}
            catch(ReflectiveOperationException|RuntimeException error) {active=false;io.shutdown();}
        }
        void render(String raw,boolean failure) {
            own();if(!active)return;
            try {
                if(!currentUser()) {raw=null;failure=true;}
                boolean visible="0".equals(raw)||"1".equals(raw)||"2".equals(raw);
                visible=visible && !failure;
                call(preference,"setValue",new Class<?>[]{String.class},visible?raw:null);
                String summary=failure?"\u4fdd\u5b58\u6216\u8bfb\u53d6\u5931\u8d25":raw==null?"\u672a\u9009\u62e9":visible?("1".equals(raw)?BRIGHT:"0".equals(raw)?CLASSIC:FULL):"\u5f53\u524d\u4fdd\u5b58\u503c\u4e0d\u53ef\u7528";
                call(preference,"setSummary",new Class<?>[]{CharSequence.class},summary);
                loaded=!failure;setEnabled(!failure);
            }catch(ReflectiveOperationException|RuntimeException error){close();}
        }
        void read() {
            io.execute(()-> {
                try {String raw=(String)get.invoke(null,resolver,KEY,user);if(active)deliver(()->render(raw,false));}
                catch(ReflectiveOperationException|RuntimeException error){deliver(()->render(null,true));}
            });
        }
        void choose(Object choice) {
            own();if(!active||!loaded||!("0".equals(choice)||"1".equals(choice)||"2".equals(choice)))return;
            String mode=(String)choice;long token=++generation;loaded=false;
            try {setEnabled(false);}catch(ReflectiveOperationException error){close();return;}
            try {io.execute(()-> {
                if(!active)return;
                try {
                    if(!currentUser()) {deliver(()->render(null,true));return;}
                    boolean saved=(Boolean)put.invoke(null,resolver,KEY,mode,user);
                    String reread=(String)get.invoke(null,resolver,KEY,user);
                    boolean confirmed=saved && mode.equals(reread);
                    if(active)deliver(()-> {if(token==generation)render(reread,!confirmed);});
                }catch(ReflectiveOperationException|RuntimeException error){deliver(()-> {if(token==generation)render(null,true);});}
            });}catch(RejectedExecutionException error){close();}
        }
        void close() {
            active=false;++generation;io.shutdown();
            try {setEnabled(false);call(preference,"setOnPreferenceChangeListener",new Class<?>[]{Class.forName("androidx.preference.Preference$OnPreferenceChangeListener")},new Object[]{null});}
            catch(ReflectiveOperationException|RuntimeException error){/* Disabled source cannot enqueue writes. */}
        }
    }
}
