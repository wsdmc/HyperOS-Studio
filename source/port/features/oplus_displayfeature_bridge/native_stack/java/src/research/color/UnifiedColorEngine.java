package research.color;

/** Serialized request owner and replacement-output retry consumer.
 * Android supplies explicit user snapshots and trustworthy policy state.
 * Transport acknowledgement means accepted state, never panel completion. */
public final class UnifiedColorEngine {
    public static final int PROTOCOL=2;
    public static final int SESSION_FENCE=1, REPLACE_STATE=2, POLICY_GUARD=4;
    public static final int REQUIRED=SESSION_FENCE|REPLACE_STATE|POLICY_GUARD;
    public static final int TOOLBOX_STATE=0x400;
    public enum Delivery {UNBOUND,IDLE,NO_TRANSPORT,UNSUPPORTED,POLICY_HELD,RETRY,ACCEPTED}
    public static final class Session {
        public final int user;
        private final ColorRequestState.Token token;
        private Session(ColorRequestState.Token token){this.token=token;user=token.user;}
    }
    public static final class Submission {
        public final Session session;
        public final ColorOutputState.Frame frame;
        public final long connectionEpoch;
        private Submission(Session s,ColorOutputState.Frame f,long epoch) {
            session=s;frame=f;connectionEpoch=epoch;
        }
    }
    public static final class Ack {
        public final long connectionEpoch,revision;
        public final boolean accepted;
        public Ack(long epoch,long revision,boolean accepted) {
            this.connectionEpoch=epoch;this.revision=revision;this.accepted=accepted;
        }
    }
    /** begin() is a real receiver-side session fence and must revoke the old
     * lease even for the same user. replace() is an idempotent full desired
     * state replacement; it must reject an obsolete connection/session/revision.
     * Both execute outside the engine lock. Production must serialize their
     * dispatch on its one color Handler; the receiver guards late IPC itself. */
    public interface Transport {
        int version();
        int capabilities();
        long epoch();
        boolean begin(Session session)throws Exception;
        Ack replace(Submission submission)throws Exception;
        default boolean updatePolicy(boolean known,boolean blocked)throws Exception{return true;}
        default boolean updatePolicy(boolean known,boolean blocked,boolean hardKnown,boolean hardBlocked)throws Exception {
            return updatePolicy(known,blocked);
        }
        /** Current-session accepted toolbox occupancy, or -1 without authority. */
        default int toolboxState(){return -1;}
        default boolean probe()throws Exception{return epoch()>0;}
        /** Must be nonblocking: close the persistent channel, not a Binder wait. */
        default void invalidate(Session session){}
    }
    private final ColorRequestState ledger=new ColorRequestState();
    private ColorOutputState output=new ColorOutputState();
    private Session session;
    private Connection connection;
    private ColorOutputState.Frame acknowledged;
    private boolean held;
    private boolean restorePending;
    private static final class Connection {
        final Transport transport;
        final long epoch;
        final Session session;
        boolean ready;
        Connection(Transport t,Session s){transport=t;epoch=t.epoch();session=s;}
    }

    public Session bind(int user,int[] snapshot,int[] defaults) {
        Connection old;Session bound;
        synchronized(this) {
            ColorRequestState.Token token=ledger.bind(user,snapshot,defaults);
            old=connection;session=bound=new Session(token);output=new ColorOutputState();acknowledged=null;
            connection=null;held=false;restorePending=false;
        }
        if(old!=null)old.transport.invalidate(old.session);
        return bound;
    }
    /** Invalidates ownership immediately at the trusted lifecycle ingress. */
    public void invalidate() {
        Connection old;Session previous;
        synchronized(this) {
            old=connection;previous=session;
            ledger.invalidate();session=null;connection=null;acknowledged=null;
            output=new ColorOutputState();held=true;restorePending=false;
        }
        if(old!=null)old.transport.invalidate(previous);
    }
    public synchronized Session capture(int numericUser) {
        return session!=null && session.user==numericUser?session:null;
    }
    public synchronized boolean owns(Session s){return s!=null&&s==session;}
    public synchronized ColorRequestState.Plan expert(Session s,int cookie,int value,boolean blocked) {
        ColorRequestState.Plan p=ledger.expert(owns(s)?s.token:null,cookie,value,blocked);
        if(p.action==ColorRequestState.Action.SAVED_DEFERRED)restorePending=true;
        else if(p.action==ColorRequestState.Action.RESTORE||p.action==ColorRequestState.Action.RESET_ADJUSTMENTS||
                p.action==ColorRequestState.Action.WITHDRAW)restorePending=false;
        output.consume(p);return p;
    }
    public synchronized ColorRequestState.Plan ordinary(Session s,int scheme) {
        ColorRequestState.Plan p=ledger.ordinary(owns(s)?s.token:null,scheme);
        if(p.action==ColorRequestState.Action.ORDINARY)restorePending=false;
        output.consume(p);return p;
    }
    public synchronized ColorOutputState.Frame desired(){return output.desired();}
    public synchronized boolean restorePending(){return restorePending;}
    public synchronized int[] saved(Session s){return ledger.saved(owns(s)?s.token:null);}
    /** This guard blocks dispatch. The receiver must independently suspend its
     * existing expert layer under HDR/accessibility, including in-flight IPC. */
    public synchronized void hold(boolean value){held=value;}
    public void disconnected(){
        Connection old;
        synchronized(this){old=connection;connection=null;acknowledged=null;}
        if(old!=null)old.transport.invalidate(old.session);
    }

    public Delivery connect(Transport transport) {
        if(transport==null)throw new IllegalArgumentException("transport required");
        if(transport.version()!=PROTOCOL || (transport.capabilities()&REQUIRED)!=REQUIRED) {
            disconnected();return Delivery.UNSUPPORTED;
        }
        Connection next,old;
        synchronized(this) {
            if(session==null)return Delivery.UNBOUND;
            next=new Connection(transport,session);
            if(next.epoch<=0)return Delivery.UNSUPPORTED;
            old=connection;connection=next;acknowledged=null;
        }
        if(old!=null&&old.transport!=transport)old.transport.invalidate(old.session);
        boolean ready;
        try {ready=transport.begin(next.session);}catch(Exception error){ready=false;}
        synchronized(this) {
            if(connection!=next || session!=next.session)return Delivery.RETRY;
            if(transport.epoch()!=next.epoch || !ready)return Delivery.RETRY;
            next.ready=true;return Delivery.IDLE;
        }
    }
    /** Coalescing happens after every request was merged, so failed delivery
     * never drops an earlier hue/RGB/gamma update. Deferred settings remain out. */
    public Delivery flush() {
        Connection current;Submission submission;
        synchronized(this) {
            if(session==null)return Delivery.UNBOUND;
            ColorOutputState.Frame frame=output.desired();
            if(frame==null)return Delivery.IDLE;
            if(!frame.executable())return Delivery.UNSUPPORTED;
            if(held && frame.adjustments)return Delivery.POLICY_HELD;
            current=connection;
            if(current==null||!current.ready)return Delivery.NO_TRANSPORT;
            if(current.transport.epoch()!=current.epoch){connection=null;return Delivery.RETRY;}
            if(acknowledged==frame)return Delivery.IDLE;
            submission=new Submission(session,frame,current.epoch);
        }
        Ack ack;
        try {ack=current.transport.replace(submission);}catch(Exception error){return Delivery.RETRY;}
        synchronized(this) {
            if(connection!=current || session!=submission.session || output.desired()!=submission.frame ||
               (held && submission.frame.adjustments) || current.transport.epoch()!=current.epoch)
                return Delivery.RETRY;
            if(ack==null || !ack.accepted || ack.connectionEpoch!=current.epoch ||
               ack.revision!=submission.frame.revision)return Delivery.RETRY;
            acknowledged=submission.frame;return Delivery.ACCEPTED;
        }
    }
}
