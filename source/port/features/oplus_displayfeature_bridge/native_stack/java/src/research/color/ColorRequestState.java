package research.color;

import java.util.Arrays;

/** Isolated request ledger. No Android, Binder, persistence or hardware writes.
 * Epoch and user must come from a trusted ingress before queuing a request.
 * A Plan is a desired operation, never an acknowledgement of display output. */
public final class ColorRequestState {
    public enum Action { STALE, INVALID, NEED_SNAPSHOT, SAVED_DEFERRED,
        PARAMETER, RESTORE, RESET_ADJUSTMENTS, WITHDRAW, ORDINARY }
    public enum BaseKind { UNKNOWN, ORDINARY, EXPERT }
    public enum OutputScope { NONE, BASE, RGB, SINGLE_PARAMETER, FULL_RESTORE,
        RESET_ADJUSTMENTS, WITHDRAW, ORDINARY }
    public static final class Token {
        public final int user;
        public final long epoch;
        private Token(int user, long epoch) { this.user=user; this.epoch=epoch; }
    }
    public static final class Plan {
        public final Action action;
        public final OutputScope outputScope;
        public final int cookie, value;
        public final long revision;
        public final BaseKind baseKind;
        public final int baseValue;
        public final boolean adjustments;
        private final Token session;
        private final int[] values;
        private Plan(Action action,long revision,BaseKind kind,int base,
                     boolean adjustments,int[] values,Token session,int cookie,int value) {
            this.action=action;this.revision=revision;this.baseKind=kind;
            this.baseValue=base;this.adjustments=adjustments;
            this.session=session;this.cookie=cookie;this.value=value;
            this.outputScope=scope(action,cookie);
            this.values=values==null?null:values.clone();
        }
        private static OutputScope scope(Action action,int cookie) {
            switch(action) {
                case PARAMETER:return cookie==0?OutputScope.BASE:
                    cookie<=3?OutputScope.RGB:OutputScope.SINGLE_PARAMETER;
                case RESTORE:return OutputScope.FULL_RESTORE;
                case RESET_ADJUSTMENTS:return OutputScope.RESET_ADJUSTMENTS;
                case WITHDRAW:return OutputScope.WITHDRAW;
                case ORDINARY:return OutputScope.ORDINARY;
                default:return OutputScope.NONE;
            }
        }
        public int[] values() { return values==null?null:values.clone(); }
        /** A stock RGB update re-emits all three SAVED RGB channels. It does
         * not re-emit saved gamut, HSIC or gamma. */
        public int[] rgbValues() {
            if(outputScope!=OutputScope.RGB || values==null)return null;
            for(int i=1;i<=3;i++)if(!valid(i,values[i]))return null;
            return Arrays.copyOfRange(values,1,4);
        }
        public boolean hasProvenExpertBase() {
            return baseKind==BaseKind.EXPERT && (baseValue==2 || baseValue==3);
        }
        /** Full rendering is allowed only for an explicit restore. A partial
         * request must not prematurely apply unrelated deferred saved values.
         * Matching actual SDR profile and hardware completion are external. */
        public int[] renderValues() {
            if(!adjustments || action!=Action.RESTORE ||
               !hasProvenExpertBase() || values==null)return null;
            int[] render=values.clone();render[0]=baseValue;
            return validAll(render)?render:null;
        }
    }
    private int user=-1;
    private Token session;
    private long epoch=0,revision=0;
    private int[] saved,defaults;
    private BaseKind baseKind=BaseKind.UNKNOWN;
    private int baseValue=-1;
    private boolean adjustments;
    private static final int[] LOW={0,50,50,50,-180,-50,-255,-100,170};
    private static final int[] HIGH={3,255,255,255,180,50,255,100,270};
    private static final int[] FACTORY_RESET={0,255,255,255,0,0,0,0,220};

    /** Fresh service/user session. The raw snapshot is retained; restore uses a
     * validated copy like stock. Caller reads defaults from the actual feature
     * source, not this class or a fixed device XML. Null means unknown snapshot. */
    public synchronized Token bind(int numericUser,int[] raw,int[] effectiveDefaults) {
        if(numericUser<0 || effectiveDefaults==null || effectiveDefaults.length!=9 ||
           !validAll(effectiveDefaults) || (raw!=null && raw.length!=9))
            throw new IllegalArgumentException("numeric user and complete valid defaults required");
        // Native reset/restore normalization hard-codes these eight values.
        // A differing UI feature default needs explicit policy reconciliation.
        for(int i=1;i<9;i++)if(effectiveDefaults[i]!=FACTORY_RESET[i])
            throw new IllegalArgumentException("UI defaults disagree with the proven HAL reset");
        if(epoch==Long.MAX_VALUE)throw new IllegalStateException("epoch exhausted");
        user=numericUser;++epoch;revision=0;
        defaults=effectiveDefaults.clone();saved=raw==null?null:raw.clone();
        baseKind=BaseKind.UNKNOWN;baseValue=-1;adjustments=false;
        session=new Token(user,epoch);
        return session;
    }
    /** Use when switching away or losing the authoritative service instance. */
    public synchronized void invalidate() {
        if(epoch==Long.MAX_VALUE)throw new IllegalStateException("epoch exhausted");
        ++epoch;user=-1;session=null;saved=null;defaults=null;
        baseKind=BaseKind.UNKNOWN;baseValue=-1;adjustments=false;
    }
    private boolean owns(Token t) { return t!=null && t==session && user>=0; }
    /** A freshness query, not an atomic hardware commit. Production must also
     * serialize the consumer or carry the session/revision through its IPC. */
    public synchronized boolean isCurrent(Token token,Plan p) {
        return owns(token) && p!=null && p.session==session &&
            p.revision==revision && p.outputScope!=OutputScope.NONE;
    }
    private static boolean valid(int cookie,int value) {
        return cookie>=0 && cookie<9 && value>=LOW[cookie] && value<=HIGH[cookie];
    }
    private static boolean validAll(int[] values) {
        for(int i=0;i<9;i++)if(!valid(i,values[i]))return false;
        return true;
    }
    private int[] validated() {
        int[] value=saved.clone();
        for(int i=0;i<9;i++)if(!valid(i,value[i]))value[i]=defaults[i];
        return value;
    }
    private Plan plan(Action action,int[] values) {
        return plan(action,values,-1,0);
    }
    private Plan plan(Action action,int[] values,int cookie,int value) {
        return new Plan(action,revision,baseKind,baseValue,adjustments,values,session,cookie,value);
    }
    public synchronized int[] saved(Token token) {
        return owns(token)&&saved!=null?saved.clone():null;
    }
    /** Internal ordinary scheme transition, already associated with a numeric
     * user. Native/automatic expert values remain stored but unimplemented. */
    public synchronized Plan ordinary(Token token,int scheme) {
        if(!owns(token))return plan(Action.STALE,null);
        int setting=scheme==1?303:scheme==2?307:scheme==3?301:-1;
        if(setting<0)return plan(Action.INVALID,null);
        if(revision==Long.MAX_VALUE)return plan(Action.INVALID,null);
        ++revision;baseKind=BaseKind.ORDINARY;baseValue=setting;adjustments=false;
        return plan(Action.ORDINARY,saved);
    }
    /** Mode26 only. All other Android policy decisions are caller-owned.
     * blocked means known original game/VideoBox/HDR exclusion; accessibility
     * and capability arbitration must still occur in the production host. */
    public synchronized Plan expert(Token token,int cookie,int value,boolean blocked) {
        if(!owns(token))return plan(Action.STALE,null);
        if(cookie<0 || cookie>11 || (cookie<9 && !valid(cookie,value)) || revision==Long.MAX_VALUE)
            return plan(Action.INVALID,null);
        // No compiled-in snapshot can stand in for another user's saved state.
        if(saved==null && cookie!=9 && cookie!=11)return plan(Action.NEED_SNAPSHOT,null);
        ++revision;
        if(cookie==9) {
            saved=defaults.clone();
            // Original reset changes adjustments/gamma, not feature3 base.
            // Identity adjustments can be represented as no additional layer.
            adjustments=false;
            return plan(Action.RESET_ADJUSTMENTS,saved);
        }
        if(cookie==11) {
            adjustments=false;
            return plan(Action.WITHDRAW,saved);
        }
        if(cookie<9)saved[cookie]=value;
        if(blocked)return plan(Action.SAVED_DEFERRED,saved);
        if(cookie==10) {
            int[] active=validated();baseKind=BaseKind.EXPERT;baseValue=active[0];adjustments=true;
            return plan(Action.RESTORE,active);
        }
        if(cookie==0){baseKind=BaseKind.EXPERT;baseValue=value;}
        adjustments=true;
        return plan(Action.PARAMETER,saved,cookie,value);
    }
    @Override public synchronized String toString() {
        return "ColorRequestState(user="+user+",epoch="+epoch+",revision="+revision+
            ",base="+baseKind+":"+baseValue+",values="+Arrays.toString(saved)+")";
    }
}
