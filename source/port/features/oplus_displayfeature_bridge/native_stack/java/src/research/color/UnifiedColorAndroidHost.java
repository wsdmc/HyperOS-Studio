package research.color;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/** Android lifecycle and Binder ingress seam. Interception is armed only when
 * trustworthy policy is available and the real protocol-2 session fence
 * succeeds. Old callbacks cannot arm it. */
public final class UnifiedColorAndroidHost {
    public static final String ENABLED="debug.op13.color.unified_host";
    public static final int TEMPERATURE_MODE=23,TEMPERATURE_NEUTRAL=2;
    public enum Status {UNBOUND,DISABLED,READY,STALE,ERROR,NO_SNAPSHOT,NO_TRANSPORT,QUEUED,POST_FAILED}
    public interface Endpoint {
        Object owner();boolean enabled()throws Exception;boolean post(Runnable task);boolean onHandler();
        int currentUser()throws Exception;int scheme(int user)throws Exception;
        int[] defaults()throws Exception;int[] snapshot(int user,int[] defaults)throws Exception;
        boolean policyKnown();boolean blocked()throws Exception;boolean accessibility()throws Exception;
        default boolean hardPolicyKnown(){return policyKnown();}
        default boolean hardBlocked()throws Exception{return blocked()||accessibility();}
        void requestMode(int user,int mode)throws Exception;
        int temperature(int user)throws Exception;
        void ordinaryTemperature(int user,int scheme,int value)throws Exception;
        void clearOrdinaryTemperature(int user)throws Exception;
        default void observe(int user)throws Exception{}
        default void clearObserver()throws Exception{}
        default void observePolicy(int user,Runnable changed)throws Exception{}
        default void policyInvalidated(){}
        default void accessibilityChanged(){}
        default void requested(int mode){}
        default boolean probeBeforePolicy(){return false;}
        default void backendCapabilities(int capabilities){}
        default boolean toolboxState(int flags){return false;}
        default boolean postDelayed(Runnable task,long delay){return false;}
        default boolean healthChecksEnabled(){return false;}
        default void removeCallbacks(Runnable task){}
        default boolean refreshPolicyRoute(int user,Runnable changed)throws Exception{return false;}
        default UnifiedColorEngine.Transport connectTransport()throws Exception{return null;}
    }
    private static final Object LOCK=new Object();
    private static volatile Owner current;
    private static volatile Status status=Status.UNBOUND;
    private static volatile Object featureService;
    private UnifiedColorAndroidHost(){}
    private static final class Owner {
        final Endpoint endpoint;
        final UnifiedColorEngine engine=new UnifiedColorEngine();
        final ColorIngressQueue ingress;
        long lifecycle;
        int target=-1;
        int ordinaryScheme,ordinaryTemperature;
        // Request bookkeeping only; the void DFMS path has no panel receipt.
        boolean neutralTemperatureRequested;
        volatile boolean armed;
        // Remains true until a stock composition restore is actually attempted.
        boolean forced;
        UnifiedColorEngine.Transport transport;
        boolean outputRunning;
        boolean stockMayHaveChanged;
        boolean connecting;
        boolean setupReady;
        HealthTask healthTask;
        Owner(Endpoint e){endpoint=e;ingress=new ColorIngressQueue(engine,e::post,this::blocked,this::output);}
        boolean blocked(){try{return endpoint.blocked();}catch(Exception error){return true;}}
        void output() {
            synchronized(LOCK){if(this!=current || !armed)return;}
            if(!endpoint.onHandler()){status=Status.ERROR;return;}
            if(outputRunning)return;
            outputRunning=true;
            String phase="policy";
            try {
                boolean accessibility=endpoint.accessibility(),blocked=blocked();
                // First suspend the receiver, including its already accepted
                // layer. Never unpause the old desired frame on HDR exit.
                if(!transport.updatePolicy(endpoint.policyKnown(),true,endpoint.hardPolicyKnown(),endpoint.hardBlocked())) {
                    disconnected(this);return;
                }
                engine.hold(accessibility||blocked||!endpoint.policyKnown());
                if(!endpoint.policyKnown()||blocked||accessibility)return;
                UnifiedColorEngine.Session session=engine.capture(endpoint.currentUser());
                if(session==null)return;
                int scheme=endpoint.scheme(session.user);
                ColorOutputState.Frame frame=engine.desired();
                if(scheme==4 && engine.restorePending())engine.expert(session,10,0,false);
                else if(scheme>=1&&scheme<=3 && (frame==null||frame.baseKind!=ColorRequestState.BaseKind.ORDINARY)) {
                    engine.ordinary(session,scheme);ordinaryScheme=scheme;ordinaryTemperature=endpoint.temperature(session.user);
                }
                frame=engine.desired();if(frame==null||!frame.executable())return;
                // Ordinary temperature is a separate global PCC component.
                // Remove it before expert mode or PA/gamma can be submitted;
                // the bridge's independent mode23 preserves eye-care PCC.
                if(frame.baseKind==ColorRequestState.BaseKind.EXPERT && !neutralTemperatureRequested) {
                    if(!engine.owns(session))return;
                    phase="temperature";
                    endpoint.clearOrdinaryTemperature(session.user);
                    neutralTemperatureRequested=true;
                }
                int mode=frame.baseKind==ColorRequestState.BaseKind.EXPERT?301:frame.baseValue;
                phase="mode";
                if(mode>=0)endpoint.requestMode(session.user,mode);
                phase="replace";
                UnifiedColorEngine.Delivery delivery=engine.flush();
                if(delivery==UnifiedColorEngine.Delivery.ACCEPTED||delivery==UnifiedColorEngine.Delivery.IDLE) {
                    if(!engine.owns(session)||!endpoint.policyKnown()||blocked()||endpoint.accessibility())return;
                    // Replace is acknowledged under the paused policy revision;
                    // only the new desired is now eligible for receiver output.
                    phase="unpause";
                    if(!transport.updatePolicy(true,false,endpoint.hardPolicyKnown(),endpoint.hardBlocked())){disconnected(this);return;}
                    // Clear the old expert replacement before sending the
                    // separate stock cold/warm command. Never use expert RGB.
                    if(frame.baseKind==ColorRequestState.BaseKind.ORDINARY && engine.owns(session)) {
                        endpoint.ordinaryTemperature(session.user,ordinaryScheme,ordinaryTemperature);
                        neutralTemperatureRequested=ordinaryTemperature==TEMPERATURE_NEUTRAL;
                    }
                }else if(delivery!=UnifiedColorEngine.Delivery.POLICY_HELD)disconnected(this);
            }catch(Exception|LinkageError error){ColorWireTransport.diagnostic("host-output-"+phase,error);disconnected(this);status=Status.ERROR;}
            finally {outputRunning=false;}
        }
    }
    public static Status status(){return status;}
    public static void bindFeatureService(Object service){featureService=service;}
    private static void disconnected(Owner owner) {
        synchronized(LOCK){if(owner!=current)return;owner.armed=false;owner.neutralTemperatureRequested=false;status=Status.NO_TRANSPORT;}
        owner.engine.disconnected();
        closeProbe(owner);
        owner.endpoint.toolboxState(-1);
        // A swallowed settings event must not leave ordinary output missing
        // forever after a failed socket write. Revoke the lease first, then
        // replay its explicitly captured stock command while still on CDS.
        try {
            int user=owner.endpoint.currentUser();
            if(owner.engine.capture(user)!=null && owner.ordinaryScheme>=1 && owner.ordinaryScheme<=3 &&
               owner.engine.desired()!=null && owner.engine.desired().baseKind==ColorRequestState.BaseKind.ORDINARY &&
               owner.endpoint.policyKnown() && !owner.blocked() && !owner.endpoint.accessibility()) {
                owner.endpoint.requestMode(user,owner.engine.desired().baseValue);
                owner.endpoint.ordinaryTemperature(user,owner.ordinaryScheme,owner.ordinaryTemperature);
            }
        }catch(Exception|LinkageError error){status=Status.ERROR;}
        scheduleHealth(owner);
    }
    /** Called only on the current CDS Handler. Transport exposes state only
     * after a matching user/session reply; fresh connections begin unknown. */
    private static boolean publishToolbox(Owner owner) {
        if(owner!=current||owner.transport==null)return false;
        return owner.endpoint.toolboxState(owner.transport.toolboxState());
    }
    /** Immutable registration identity survives ContentObserver's own queued
     * notification. Re-reading USER_CURRENT inside onChange cannot do this. */
    private static final class Registration {
        final Owner owner;final long lifecycle;final int user;
        Registration(Owner value,long generation,int numericUser){owner=value;lifecycle=generation;user=numericUser;}
    }
    public static Object captureObserver(Object service) {
        synchronized(LOCK) {
            Owner owner=current;if(owner==null||owner.endpoint.owner()!=service)return null;
            try {return new Registration(owner,owner.lifecycle,owner.endpoint.currentUser());}
            catch(Exception error){status=Status.ERROR;return null;}
        }
    }
    public static void observerDetached(Object service) {
        Owner owner=current;if(owner==null||owner.endpoint.owner()!=service)return;
        synchronized(LOCK){owner.setupReady=false;cancelHealth(owner);}
        owner.endpoint.policyInvalidated();
        if(owner.armed)owner.output();
        try {owner.endpoint.clearObserver();}catch(Exception error){status=Status.ERROR;}
    }
    /** Called after stock accessibility handling, and never does work on the
     * SF listener thread. The Endpoint owns subscription/session fencing. */
    public static void accessibilityChanged(Object service) {
        Owner owner=current;if(owner==null||owner.endpoint.owner()!=service)return;
        if(!owner.endpoint.onHandler()){status=Status.ERROR;return;}
        owner.endpoint.accessibilityChanged();
    }
    static void policyChanged(Owner owner) {
        synchronized(LOCK){if(owner!=current)return;}
        if(!owner.endpoint.onHandler()){status=Status.ERROR;return;}
        if(owner.armed)owner.output();else connectReceiver(owner);
    }
    static void policyChanged(Object service) {
        Owner owner=current;if(owner!=null&&owner.endpoint.owner()==service)policyChanged(owner);
    }
    private static void policyLost(Object service) {
        Owner owner=current;
        if(owner==null||owner.endpoint.owner()!=service)return;
        // HDR publisher holds its subscription lock. Do not acquire LOCK:
        // lifecycle close takes the reverse order while fencing subscriptions.
        owner.armed=false;owner.neutralTemperatureRequested=false;status=Status.NO_TRANSPORT;
        // Producer-thread failure cannot be posted. Close only; no fallback
        // Binder or Settings writes are permitted on that producer thread.
        owner.engine.disconnected();
        closeProbe(owner);
    }
    private static void closeProbe(Owner owner) {
        if(owner.transport instanceof java.io.Closeable) {
            try{((java.io.Closeable)owner.transport).close();}catch(java.io.IOException ignored){/* EOF revokes. */}
        }
    }
    private static final class FeatureRequest {
        final Owner owner;final long lifecycle;final int mode;
        final UnifiedColorEngine.Session session;
        final UnifiedColorEngine.Transport transport;
        FeatureRequest(Owner value,int effect,UnifiedColorEngine.Session captured) {
            owner=value;lifecycle=value.lifecycle;mode=effect;session=captured;transport=value.transport;
        }
        boolean currentLease() {
            return owner==UnifiedColorAndroidHost.current&&owner.lifecycle==lifecycle&&
                owner.engine.owns(session)&&owner.transport==transport;
        }
        boolean current()throws Exception {return currentLease()&&owner.endpoint.currentUser()==session.user;}
    }
    private static void featureRequestLost(FeatureRequest request) {
        synchronized(LOCK) {
            if(request.currentLease())policyLost(request.owner.endpoint.owner());
        }
    }
    /** Captured at the synchronous DFMS dispatch entry, before it calls HAL.
     * A completion must never borrow a new user's session or a reconnected lease. */
    public static Object captureFeatureRequest(int mode) {
        if(mode!=19&&mode!=27)return null;
        final FeatureRequest request;
        synchronized(LOCK) {
            Owner owner=current;if(owner==null)return null;
            try {
                UnifiedColorEngine.Session session=owner.engine.capture(owner.endpoint.currentUser());
                if(session==null)return null;
                request=new FeatureRequest(owner,mode,session);
            }catch(Exception error){return null;}
        }
        if(!request.owner.endpoint.post(()->{
            try {if(request.current())request.owner.endpoint.requested(request.mode);}
            catch(Exception|LinkageError error){featureRequestLost(request);}
        }))featureRequestLost(request);
        return request;
    }
    /** Called after synchronous HAL dispatch returns. A void Binder return is
     * not success: only a fresh authenticated Hello may publish receiver state.
     * Native STC independently selects toolbox vs expert for every frame. */
    public static void featureCompleted(Object identity) {
        if(!(identity instanceof FeatureRequest))return;
        FeatureRequest request=(FeatureRequest)identity;
        Owner owner=request.owner;
        if(!owner.endpoint.post(()->{
            try {
                if(!request.current()||!owner.armed||request.transport==null||
                   (request.transport.capabilities()&UnifiedColorEngine.TOOLBOX_STATE)==0)return;
                if(!request.transport.probe()){if(request.currentLease())disconnected(owner);return;}
                if(!request.current())return;
                boolean changed=publishToolbox(owner);
                ColorWireTransport.diagnostic("toolbox-complete-"+(changed?"changed":"stable"),null);
                if(changed)owner.output();
            }catch(Exception|LinkageError error){ColorWireTransport.diagnostic("toolbox-complete",error);if(request.currentLease())disconnected(owner);}
        }))featureRequestLost(request);
    }
    /** Only these settings belong to the scheme transition. expert_data writes
     * are not full restores: cookie-specific Binder operations remain ordered. */
    public static boolean settingsChanged(Object service,Object identity,String key) {
        if(!"screen_optimize_mode".equals(key)&&!"screen_color_level".equals(key))return false;
        Owner owner=current;
        synchronized(LOCK) {
            if(owner==null||owner.endpoint.owner()!=service)return false;
            if(!owner.armed){owner.stockMayHaveChanged=true;return false;}
            if(!(identity instanceof Registration))return true;
            Registration registration=(Registration)identity;
            if(registration.owner!=owner||registration.lifecycle!=owner.lifecycle)return true;
            if(!owner.endpoint.onHandler()){status=Status.ERROR;return true;}
            try {
                if(registration.user<0||owner.endpoint.currentUser()!=registration.user)return true;
                int scheme=owner.endpoint.scheme(registration.user);
                if(scheme>=1&&scheme<=3) {
                    int temperature=owner.endpoint.temperature(registration.user);
                    ColorIngressQueue.Result result=owner.ingress.ordinary(registration.user,scheme,()->{
                        owner.ordinaryScheme=scheme;owner.ordinaryTemperature=temperature;
                    });
                    status=result==ColorIngressQueue.Result.QUEUED?Status.QUEUED:
                        result==ColorIngressQueue.Result.POST_FAILED?Status.POST_FAILED:Status.STALE;
                    if(result==ColorIngressQueue.Result.POST_FAILED)disconnected(owner);
                }else if(scheme==4 && "screen_optimize_mode".equals(key)) {
                    ColorIngressQueue.Result result=owner.ingress.expert(registration.user,10,0);
                    status=result==ColorIngressQueue.Result.QUEUED?Status.QUEUED:Status.STALE;
                    if(result==ColorIngressQueue.Result.POST_FAILED)disconnected(owner);
                }
            }catch(Exception|LinkageError error){disconnected(owner);status=Status.ERROR;}
            return true;
        }
    }
    /** DFMS's old USER_CURRENT message contains no trustworthy event identity.
     * While armed, the explicit CDS registration owns both ordinary and expert
     * transitions; while unarmed the original DFMS path remains available. */
    public static boolean ownsSchemeChange(){return ownsExpertRestore();}
    public static void bind(Object service) {
        try {bindEndpoint(new AndroidEndpoint(service));}
        catch(Exception|LinkageError error){status=Status.ERROR;ColorWireTransport.diagnostic("host-bind",error);}
    }
    static void bindEndpoint(Endpoint endpoint) {
        synchronized(LOCK) {
            if(current!=null){cancelHealth(current);current.endpoint.policyInvalidated();current.engine.invalidate();closeProbe(current);}
            current=new Owner(endpoint);status=Status.DISABLED;
        }
    }
    /** Invoked before CDS posts its user-switch message, including user stop. */
    public static void userChanging(Object service,int numericUser) {
        synchronized(LOCK) {
            Owner owner=current;if(owner==null||owner.endpoint.owner()!=service)return;
            owner.lifecycle++;owner.target=numericUser;owner.armed=false;
            owner.neutralTemperatureRequested=false;
            owner.endpoint.policyInvalidated();
            closeProbe(owner);
            owner.setupReady=false;cancelHealth(owner);
            owner.engine.invalidate();status=Status.STALE;
        }
    }
    /** Called at the end of the actual CDS setup, on the CDS Handler. */
    public static void setupComplete(Object service) {
        Owner owner=current;long generation;
        synchronized(LOCK) {
            if(owner==null||owner.endpoint.owner()!=service)return;
            generation=owner.lifecycle;
        }
        if(!owner.endpoint.onHandler()){status=Status.ERROR;return;}
        try {
            if(!owner.endpoint.enabled()){status=Status.DISABLED;return;}
            int user=owner.endpoint.currentUser();
            if(user<0)return;
            synchronized(LOCK){if(owner.engine.capture(user)!=null)return;}
            int[] defaults=owner.endpoint.defaults(),snapshot=owner.endpoint.snapshot(user,defaults);
            int scheme=owner.endpoint.scheme(user);
            int temperature=scheme>=1&&scheme<=3?owner.endpoint.temperature(user):0;
            synchronized(LOCK) {
                if(owner!=current || owner.lifecycle!=generation ||
                   (owner.target>=0 && owner.target!=user) || owner.endpoint.currentUser()!=user) {
                    status=Status.STALE;return;
                }
                // Repeated setup must not discard UI requests already consumed.
                if(owner.engine.capture(user)!=null)return;
                UnifiedColorEngine.Session session=owner.engine.bind(user,snapshot,defaults);
                owner.stockMayHaveChanged=false;
                owner.neutralTemperatureRequested=false;
                if(scheme==4)owner.engine.expert(session,10,0,owner.blocked());
                else {owner.engine.ordinary(session,scheme);owner.ordinaryScheme=scheme;owner.ordinaryTemperature=temperature;}
                status=snapshot==null?Status.NO_SNAPSHOT:Status.NO_TRANSPORT;
            }
            owner.endpoint.observe(user);
            owner.setupReady=true;
            owner.endpoint.observePolicy(user,()->policyChanged(owner));
            connectReceiver(owner);
        }catch(Exception|LinkageError error){status=Status.ERROR;ColorWireTransport.diagnostic("host-setup",error);}
        finally {scheduleHealth(owner);}
    }
    /** Explicit connector seam on the CDS Handler. No registration from old
     * mode26/30000 callbacks is accepted. */
    public static void installTransport(Object service,UnifiedColorEngine.Transport transport) {
        Owner owner=current;
        synchronized(LOCK) {
            if(owner==null||owner.endpoint.owner()!=service)return;
            if(!owner.endpoint.onHandler()){status=Status.ERROR;return;}
            if(owner.transport!=transport) {
                owner.engine.disconnected();owner.transport=transport;
            }
            owner.armed=false;
            owner.neutralTemperatureRequested=false;
        }
        owner.endpoint.backendCapabilities(transport.capabilities());
        arm(owner);
    }
    private static void connectReceiver(Owner owner) {
        if(owner.connecting)return;
        final long lifecycle=owner.lifecycle;
        owner.connecting=true;
        try {
            if(!owner.endpoint.policyKnown()&&!owner.endpoint.probeBeforePolicy()){status=Status.NO_TRANSPORT;return;}
            if(owner.transport==null||owner.transport.epoch()==0) {
                UnifiedColorEngine.Transport connected=owner.endpoint.connectTransport();
                synchronized(LOCK) {
                    if(owner!=current||owner.lifecycle!=lifecycle) {
                        if(connected instanceof java.io.Closeable)((java.io.Closeable)connected).close();
                        return;
                    }
                    owner.transport=connected;
                }
            }
            if(owner!=current||owner.lifecycle!=lifecycle)return;
            if(owner.transport!=null)owner.endpoint.backendCapabilities(owner.transport.capabilities());
            arm(owner);
        }catch(Exception|LinkageError error){status=Status.NO_TRANSPORT;ColorWireTransport.diagnostic("host-connect",error);}
        finally {owner.connecting=false;}
    }
    private static void scheduleHealth(Owner owner) {
        synchronized(LOCK) {
            if(owner!=current||!owner.setupReady||owner.healthTask!=null||!owner.endpoint.healthChecksEnabled())return;
            HealthTask task=new HealthTask(owner,owner.lifecycle);owner.healthTask=task;
            if(!owner.endpoint.postDelayed(task,2000)){owner.healthTask=null;status=Status.POST_FAILED;}
        }
    }
    private static void cancelHealth(Owner owner) {
        HealthTask task=owner.healthTask;owner.healthTask=null;
        if(task!=null)owner.endpoint.removeCallbacks(task);
    }
    /** One Handler task belongs to one completed setup/lifecycle. A healthy
     * tick observes Hello and reconciles only changed source state. Stable
     * occupancy does not submit Policy or color output repeatedly. */
    private static final class HealthTask implements Runnable {
        final Owner owner;final long lifecycle;
        HealthTask(Owner value,long generation){owner=value;lifecycle=generation;}
        boolean current(){return owner==UnifiedColorAndroidHost.current&&owner.setupReady&&
            owner.lifecycle==lifecycle&&owner.healthTask==this;}
        public void run() {
            synchronized(LOCK){if(!current())return;}
            try {
                if(!owner.endpoint.onHandler()){status=Status.ERROR;return;}
                int user=owner.endpoint.currentUser();
                if(owner.engine.capture(user)==null)return;
                if(owner.transport!=null) {
                    boolean healthy=false;
                    try {healthy=owner.transport.epoch()>0&&owner.transport.probe();}
                    catch(Exception|LinkageError error){ColorWireTransport.diagnostic("host-probe",error);}
                    // EOF closes the real wire transport. A failed probe must
                    // still reach route refresh and connectReceiver below;
                    // otherwise every tick probes the same closed channel and
                    // recovery depends on an unrelated policy callback.
                    if(!healthy)disconnected(owner);
                }
                synchronized(LOCK){if(!current())return;}
                boolean changed=owner.endpoint.refreshPolicyRoute(user,()->policyChanged(owner));
                synchronized(LOCK){if(!current())return;}
                if(changed&&owner.transport!=null&&owner.transport.epoch()>0)
                    owner.endpoint.backendCapabilities(owner.transport.capabilities());
                boolean toolboxChanged=publishToolbox(owner);
                synchronized(LOCK){if(!current())return;}
                if(toolboxChanged&&owner.armed)owner.output();
                if(!owner.armed)connectReceiver(owner);
            }catch(Exception|LinkageError error){ColorWireTransport.diagnostic("host-health",error);disconnected(owner);}
            finally {
                synchronized(LOCK) {
                    if(current()&&!owner.endpoint.postDelayed(this,2000)) {
                        owner.healthTask=null;status=Status.POST_FAILED;
                    }
                }
            }
        }
    }
    private static void arm(Owner owner) {
        UnifiedColorEngine.Transport transport;long lifecycle;
        synchronized(LOCK){if(owner!=current)return;transport=owner.transport;lifecycle=owner.lifecycle;}
        if(transport==null){status=Status.NO_TRANSPORT;return;}
        // New receiver's source truth is fenced by Begin; requiring game/video
        // before that fence would deadlock first setup or a user switch.
        if(!owner.endpoint.policyKnown()&&
            !((transport.capabilities()&UnifiedColorEngine.TOOLBOX_STATE)!=0&&owner.endpoint.hardPolicyKnown())) {
            status=Status.NO_TRANSPORT;return;
        }
        try {
            if(owner.stockMayHaveChanged) {
                int user=owner.endpoint.currentUser();
                if(owner.engine.capture(user)==null)return;
                int[] defaults=owner.endpoint.defaults(),saved=owner.endpoint.snapshot(user,defaults);
                if(saved==null){status=Status.NO_SNAPSHOT;return;}
                // Interception was off, so its old in-memory saved values are
                // not authoritative. Rebind to an explicit-user current row.
                // Production sockets are closed by rebind and need reconnect.
                UnifiedColorEngine.Session session=owner.engine.bind(user,saved,defaults);
                int scheme=owner.endpoint.scheme(user);
                if(scheme==4)owner.engine.expert(session,10,0,owner.blocked());
                else {owner.engine.ordinary(session,scheme);owner.ordinaryScheme=scheme;owner.ordinaryTemperature=owner.endpoint.temperature(user);}
                owner.stockMayHaveChanged=false;
                if(transport.epoch()==0){owner.transport=null;owner.connecting=false;connectReceiver(owner);return;}
            }
        }catch(Exception|LinkageError error){status=Status.ERROR;ColorWireTransport.diagnostic("host-arm-snapshot",error);return;}
        UnifiedColorEngine.Delivery result=owner.engine.connect(transport);
        if(result!=UnifiedColorEngine.Delivery.IDLE)ColorWireTransport.diagnostic("host-arm-"+result,null);
        synchronized(LOCK) {
            if(owner!=current||owner.transport!=transport||owner.lifecycle!=lifecycle)return;
            owner.armed=result==UnifiedColorEngine.Delivery.IDLE;
            // A successful fence reacquires ownership. The unarmed stock
            // path may have changed global temperature even when both the
            // Java Owner and its saved Session objects are unchanged.
            if(owner.armed)owner.neutralTemperatureRequested=false;
            status=owner.armed?Status.READY:Status.NO_TRANSPORT;
        }
        if(owner.armed)publishToolbox(owner);
        if(owner.armed)owner.output();
    }
    /** Smali captures numeric caller user with UserHandle.getCallingUserId on
     * the original Binder thread, after existing permission/death bookkeeping. */
    public static boolean binderRequest(int mode,int value,int cookie,int callerUser) {
        if(mode!=26)return false;
        Owner owner=current;
        synchronized(LOCK){
            if(owner==null)return false;
            if(!owner.armed){if(owner.engine.capture(callerUser)!=null)owner.stockMayHaveChanged=true;return false;}
        }
        // Once ownership is armed, stale or invalid expert requests must not
        // fall through to the old unversioned HAL path.
        ColorIngressQueue.Result result=owner.ingress.expert(callerUser,cookie,value);
        status=result==ColorIngressQueue.Result.QUEUED?Status.QUEUED:
            result==ColorIngressQueue.Result.POST_FAILED?Status.POST_FAILED:Status.STALE;
        return true;
    }
    /** Replaces only the old boot nine-cookie loop after the new owner is
     * armed. Setup already loaded an explicit-user snapshot exactly once. */
    public static boolean ownsExpertRestore() {
        Owner owner=current;synchronized(LOCK){return owner!=null&&owner.armed;}
    }
    /** Called after stock getColorModeInternal and composition mapping.
     * This is a proposed force value, not evidence SF/HWC accepted it. */
    public static int composition(Object service,int effectiveMode,int original) {
        Owner owner=current;
        if(owner==null||owner.endpoint.owner()!=service)return original;
        if(!owner.endpoint.onHandler()){status=Status.ERROR;return original;}
        synchronized(LOCK) {
            try {
                ColorOutputState.Frame frame=owner.engine.desired();
                if(owner.armed && owner.endpoint.enabled() && owner.endpoint.policyKnown() && !owner.blocked() && !owner.endpoint.accessibility() &&
                   effectiveMode==301 && frame!=null && frame.executable() &&
                   frame.baseKind==ColorRequestState.BaseKind.EXPERT) {
                    owner.forced=true;return frame.baseValue==2?9:7;
                }
            }catch(Exception|LinkageError error){status=Status.ERROR;}
            if(owner.forced) {
                // -1 omits the second integer and leaves the previous force.
                // Keep emitting an explicit restore on later calls too: a
                // failed Binder transaction must not lose the restore intent.
                return original>=0?original:0;
            }
            return original;
        }
    }
    private static final class AndroidEndpoint implements Endpoint {
        final Object service,handler,resolver,looper;
        final Field user;
        final Method post,postDelayed,removeCallbacks,getInt,getString,putInt,property,defaults,byCookie,fromJson,getMode,applyMode,accessibility,myLooper;
        final Constructor<?> json;
        final Field observer;
        final Method uri,register;
        volatile ColorPolicyRuntime policy;
        Runnable propertyCallback;
        Method propertyGet,removePropertyCallback;
        boolean legacyVideoOnly;
        boolean policyReady;
        int route;
        String videoVersion;
        AndroidEndpoint(Object value)throws Exception {
            service=value;Class<?> cls=value.getClass();
            if(!cls.getName().equals("com.android.server.display.color.ColorDisplayService"))throw new IllegalArgumentException("CDS required");
            user=cls.getDeclaredField("mCurrentUser");user.setAccessible(true);
            observer=cls.getDeclaredField("mContentObserver");observer.setAccessible(true);
            Field field=cls.getDeclaredField("mHandler");field.setAccessible(true);handler=field.get(service);
            Object context=cls.getMethod("getContext").invoke(service);
            resolver=Class.forName("android.content.Context").getMethod("getContentResolver").invoke(context);
            Class<?> cr=Class.forName("android.content.ContentResolver"),system=Class.forName("android.provider.Settings$System");
            getInt=system.getMethod("getIntForUser",cr,String.class,int.class,int.class);
            getString=system.getMethod("getStringForUser",cr,String.class,int.class);
            putInt=system.getMethod("putIntForUser",cr,String.class,int.class,int.class);
            uri=system.getMethod("getUriFor",String.class);
            register=cr.getMethod("registerContentObserver",Class.forName("android.net.Uri"),boolean.class,
                Class.forName("android.database.ContentObserver"),int.class);
            property=Class.forName("android.os.SystemProperties").getMethod("getBoolean",String.class,boolean.class);
            post=Class.forName("android.os.Handler").getMethod("post",Runnable.class);
            postDelayed=Class.forName("android.os.Handler").getMethod("postDelayed",Runnable.class,long.class);
            removeCallbacks=Class.forName("android.os.Handler").getMethod("removeCallbacks",Runnable.class);
            looper=Class.forName("android.os.Handler").getMethod("getLooper").invoke(handler);
            myLooper=Class.forName("android.os.Looper").getMethod("myLooper");
            Class<?> data=Class.forName("com.android.server.display.expertmode.ExpertData"),jo=Class.forName("org.json.JSONObject");
            defaults=data.getMethod("getDefaultValue");byCookie=data.getMethod("getByCookie",int.class);
            fromJson=data.getMethod("createFromJson",jo);json=jo.getConstructor(String.class);
            getMode=cls.getDeclaredMethod("getColorModeInternal");getMode.setAccessible(true);
            applyMode=cls.getDeclaredMethod("onDisplayColorModeChanged",int.class);applyMode.setAccessible(true);
            accessibility=cls.getDeclaredMethod("isAccessibilityEnabled");accessibility.setAccessible(true);
        }
        public Object owner(){return service;}
        public boolean enabled()throws Exception{return (Boolean)property.invoke(null,ENABLED,false);}
        public boolean post(Runnable task){try{return (Boolean)post.invoke(handler,task);}catch(Exception error){return false;}}
        public boolean postDelayed(Runnable task,long delay){
            try{return (Boolean)postDelayed.invoke(handler,task,delay);}
            catch(Exception error){return false;}
        }
        public boolean healthChecksEnabled(){return true;}
        public void removeCallbacks(Runnable task){try{removeCallbacks.invoke(handler,task);}catch(Exception ignored){/* Lifecycle still fences queued work. */}}
        public boolean onHandler(){try{return myLooper.invoke(null)==looper;}catch(Exception error){return false;}}
        public int currentUser()throws Exception{return user.getInt(service);}
        public int scheme(int numericUser)throws Exception{
            int fallback=Class.forName("android.provider.MiuiSettings$ScreenEffect").getField("DEFAULT_SCREEN_OPTIMIZE_MODE").getInt(null);
            return (Integer)getInt.invoke(null,resolver,"screen_optimize_mode",fallback,numericUser);
        }
        public int temperature(int numericUser)throws Exception{return (Integer)getInt.invoke(null,resolver,"screen_color_level",2,numericUser);}
        public void observe(int numericUser)throws Exception {
            if(currentUser()!=numericUser)throw new IllegalStateException("observer user changed");
            Object target=observer.get(service);if(target==null)throw new IllegalStateException("CDS observer absent");
            for(String key:new String[]{"screen_optimize_mode","screen_color_level"})
                register.invoke(resolver,uri.invoke(null,key),false,target,numericUser);
        }
        public void clearObserver()throws Exception {observer.set(service,null);}
        public void observePolicy(int numericUser,Runnable changed)throws Exception {
            policyInvalidated();
            ColorPolicyRuntime runtime=new ColorPolicyRuntime(numericUser,new ColorPolicyRuntime.Host(){
                public boolean post(Runnable task){return AndroidEndpoint.this.post(task);}
                public boolean current(int expected){
                    try{return currentUser()==expected&&policy!=null;}
                    catch(Exception error){return false;}
                }
                public boolean accessibility()throws Exception{return AndroidEndpoint.this.accessibility();}
                public void changed(){changed.run();}
                public void lost(){policyLost(service);}
            });
            policy=runtime;runtime.start();
            // Match kb/g.s branch priority. A mixed V0/V1 route or a layer V2
            // route cannot be made known by subscribing to V1 properties.
            Class<?> properties=Class.forName("android.os.SystemProperties");
            propertyGet=properties.getMethod("get",String.class,String.class);
            videoVersion=(String)propertyGet.invoke(null,"ro.vendor.video_box.version","");
            boolean layer=(Boolean)property.invoke(null,"ro.vendor.video.style.by.layer.support",false);
            boolean media=(Boolean)property.invoke(null,"ro.vendor.media.video.style.support",false);
            boolean legacy=(Boolean)Class.forName("miui.util.FeatureParser").getMethod("getBoolean",String.class,boolean.class)
                .invoke(null,"support_videobox_display_effect",false);
            route=(layer?1:0)|(media?2:0)|(legacy?4:0);
            legacyVideoOnly=!layer&&!media;
            if(layer||!media||legacy){policyReady=true;return;}
            // Register before reading. Callbacks and the first value are both
            // consumed on CDS; a queued callback reads the latest global value.
            removePropertyCallback=properties.getMethod("removeChangeCallback",Runnable.class);
            propertyCallback=()->{
                if(!post(()->{if(policy==runtime)readVideoV1(runtime);})){runtime.sourcePostFailed();}
            };
            properties.getMethod("addChangeCallback",Runnable.class).invoke(null,propertyCallback);
            runtime.videoV1Subscribed();readVideoV1(runtime);policyReady=true;
        }
        private void readVideoV1(ColorPolicyRuntime runtime) {
            try {
                String version=(String)propertyGet.invoke(null,"ro.vendor.video_box.version","");
                runtime.videoV1Changed((String)propertyGet.invoke(null,"debug.media.video.style",""),
                    (String)propertyGet.invoke(null,"debug.mi.filter.lut.open",""),"2".equals(version)?11:4);
            }catch(Exception error){runtime.videoV1Changed(null,null,4);}
        }
        public void policyInvalidated() {
            policyReady=false;legacyVideoOnly=false;
            ColorPolicyRuntime previous=policy;policy=null;if(previous!=null)previous.close();
            if(propertyCallback!=null&&removePropertyCallback!=null) {
                try{removePropertyCallback.invoke(null,propertyCallback);}catch(Exception ignored){/* Closed runtime fences callbacks. */}
            }
            propertyCallback=null;
        }
        public void accessibilityChanged(){ColorPolicyRuntime runtime=policy;if(runtime!=null)runtime.accessibilityChanged();}
        public void requested(int mode){ColorPolicyRuntime runtime=policy;if(runtime!=null)runtime.requested(mode);}
        public boolean probeBeforePolicy(){return policy!=null&&policyReady;}
        public void backendCapabilities(int capabilities){ColorPolicyRuntime runtime=policy;if(runtime!=null)runtime.backend(capabilities,legacyVideoOnly);}
        public boolean toolboxState(int flags){ColorPolicyRuntime runtime=policy;return runtime!=null&&runtime.toolboxState(flags);}
        public boolean refreshPolicyRoute(int user,Runnable changed)throws Exception {
            boolean layer=(Boolean)property.invoke(null,"ro.vendor.video.style.by.layer.support",false);
            boolean media=(Boolean)property.invoke(null,"ro.vendor.media.video.style.support",false);
            boolean legacy=(Boolean)Class.forName("miui.util.FeatureParser").getMethod("getBoolean",String.class,boolean.class)
                .invoke(null,"support_videobox_display_effect",false);
            int now=(layer?1:0)|(media?2:0)|(legacy?4:0);
            String version=(String)Class.forName("android.os.SystemProperties").getMethod("get",String.class,String.class)
                .invoke(null,"ro.vendor.video_box.version","");
            if(now==route&&version.equals(videoVersion)&&policyReady&&policy!=null&&policy.healthy())return false;
            observePolicy(user,changed);return true;
        }
        public void ordinaryTemperature(int numericUser,int scheme,int value)throws Exception {
            if(scheme<1||scheme>3)throw new IllegalArgumentException("ordinary scheme required");
            temperatureCommand(numericUser,value);
        }
        public void clearOrdinaryTemperature(int numericUser)throws Exception {
            temperatureCommand(numericUser,TEMPERATURE_NEUTRAL);
        }
        private void temperatureCommand(int numericUser,int value)throws Exception {
            if(currentUser()!=numericUser)throw new IllegalStateException("temperature user changed");
            Object feature=featureService;if(feature==null)throw new IllegalStateException("DFMS absent");
            Method effect=feature.getClass().getDeclaredMethod("setScreenEffect",int.class,int.class);
            effect.setAccessible(true);effect.invoke(feature,TEMPERATURE_MODE,value);
        }
        int[] unpack(Object data)throws Exception {
            if(data==null)return null;int[] values=new int[9];
            for(int i=0;i<9;i++)values[i]=(Integer)byCookie.invoke(data,i);return values;
        }
        public int[] defaults()throws Exception{return unpack(defaults.invoke(null));}
        public int[] snapshot(int numericUser,int[] effectiveDefaults)throws Exception {
            String raw=(String)getString.invoke(null,resolver,"expert_data",numericUser);
            // An absent row is the actual factory initial state. A malformed
            // row is unknown and must not be overwritten by these defaults.
            if(raw==null)return effectiveDefaults.clone();
            try{return unpack(fromJson.invoke(null,json.newInstance(raw)));}
            catch(ReflectiveOperationException|RuntimeException error){return null;}
        }
        public boolean accessibility()throws Exception{return (Boolean)accessibility.invoke(service);}
        public UnifiedColorEngine.Transport connectTransport()throws Exception{return ColorWireTransport.connectAndroid();}
        public boolean policyKnown(){ColorPolicyRuntime runtime=policy;return runtime!=null&&runtime.known();}
        public boolean blocked(){ColorPolicyRuntime runtime=policy;return runtime==null||runtime.blocked();}
        public boolean hardPolicyKnown(){ColorPolicyRuntime runtime=policy;return runtime!=null&&runtime.hardKnown();}
        public boolean hardBlocked(){ColorPolicyRuntime runtime=policy;return runtime==null||runtime.hardBlocked();}
        public void requestMode(int numericUser,int mode)throws Exception {
            if(currentUser()!=numericUser)throw new IllegalStateException("user changed");
            Object resources=Class.forName("android.content.Context").getMethod("getResources")
                .invoke(service.getClass().getMethod("getContext").invoke(service));
            Class<?> resourceClass=Class.forName("android.content.res.Resources");
            int array=(Integer)resourceClass.getMethod("getIdentifier",String.class,String.class,String.class)
                .invoke(resources,"config_availableColorModes","array","android");
            if(array==0)throw new IllegalStateException("color-mode resource unavailable");
            int[] valid=(int[])resourceClass.getMethod("getIntArray",int.class).invoke(resources,array);
            boolean found=false;for(int available:valid)if(available==mode)found=true;
            if(!found)throw new IllegalArgumentException("mode unavailable");
            int saved=(Integer)getInt.invoke(null,resolver,"display_color_mode",-1,numericUser);
            if(saved!=mode && !(Boolean)putInt.invoke(null,resolver,"display_color_mode",mode,numericUser))
                throw new IllegalStateException("mode save failed");
            if(currentUser()!=numericUser)return;
            applyMode.invoke(service,(Integer)getMode.invoke(service));
        }
    }
}
