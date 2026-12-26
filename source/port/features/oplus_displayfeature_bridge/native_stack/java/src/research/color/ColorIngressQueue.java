package research.color;

/** Captures identity before posting, and merges on one Android color Handler.
 * Numeric users are supplied by the Binder/lifecycle seam, never inferred on
 * a worker from Binder identity or from USER_CURRENT settings. */
public final class ColorIngressQueue {
    public enum Result {QUEUED,STALE,POST_FAILED,INVALID}
    public interface Handler {boolean post(Runnable task);}
    public interface Policy {boolean blocked();}
    private final UnifiedColorEngine engine;
    private final Handler handler;
    private final Policy policy;
    private final Runnable changed;
    public ColorIngressQueue(UnifiedColorEngine e,Handler h,Policy p) {
        this(e,h,p,()->{});
    }
    public ColorIngressQueue(UnifiedColorEngine e,Handler h,Policy p,Runnable c) {
        engine=e;handler=h;policy=p;changed=c;
    }
    /** Holding this local lock across post establishes one FIFO admission
     * order. Android Handler.post queues without executing inline. */
    public synchronized Result expert(int callerUser,int cookie,int value) {
        if(cookie<0||cookie>11)return Result.INVALID;
        UnifiedColorEngine.Session captured=engine.capture(callerUser);
        if(captured==null)return Result.STALE;
        return handler.post(()->{
            if(!engine.owns(captured))return;
            engine.expert(captured,cookie,value,policy.blocked());
            changed.run();
        })?Result.QUEUED:Result.POST_FAILED;
    }
    public synchronized Result ordinary(int targetUser,int scheme) {
        return ordinary(targetUser,scheme,()->{});
    }
    public synchronized Result ordinary(int targetUser,int scheme,Runnable merged) {
        if(scheme<1||scheme>3)return Result.INVALID;
        UnifiedColorEngine.Session captured=engine.capture(targetUser);
        if(captured==null)return Result.STALE;
        return handler.post(()->{
            if(!engine.owns(captured))return;
            engine.ordinary(captured,scheme);
            merged.run();
            changed.run();
        })?Result.QUEUED:Result.POST_FAILED;
    }
}
