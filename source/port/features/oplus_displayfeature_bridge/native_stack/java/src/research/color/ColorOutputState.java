package research.color;

/** Accumulates operations, not saved settings. Owned by UnifiedColorEngine. */
public final class ColorOutputState {
    public static final class Frame {
        public final ColorRequestState.BaseKind baseKind;
        public final int baseValue;
        public final boolean adjustments;
        public final long revision;
        private final int[] parameters;
        private Frame(ColorRequestState.BaseKind kind,int base,boolean active,long rev,int[] p) {
            baseKind=kind;baseValue=base;adjustments=active;revision=rev;parameters=p.clone();
        }
        /** Index zero is the desired base, never the database's saved gamut. */
        public int[] parameters(){return parameters.clone();}
        public boolean executable() {
            if(baseKind==ColorRequestState.BaseKind.EXPERT && baseValue!=2 && baseValue!=3)return false;
            if(!adjustments)return true;
            if(baseKind!=ColorRequestState.BaseKind.EXPERT)return false;
            int[] low={0,50,50,50,-180,-50,-255,-100,170};
            int[] high={3,255,255,255,180,50,255,100,270};
            for(int i=1;i<9;i++)if(parameters[i]<low[i]||parameters[i]>high[i])return false;
            return true;
        }
    }
    private static final int[] IDENTITY={-1,255,255,255,0,0,0,0,220};
    private int[] parameters=IDENTITY.clone();
    private Frame desired;
    private long consumed;
    public Frame desired(){return desired;}

    /** Caller holds the engine lock and creates and consumes each plan together.
     * Deferred requests advance ledger order, but never change desired output. */
    public void consume(ColorRequestState.Plan p) {
        if(p.action==ColorRequestState.Action.INVALID || p.action==ColorRequestState.Action.STALE ||
           p.action==ColorRequestState.Action.NEED_SNAPSHOT)return;
        if(p.revision!=consumed+1)throw new IllegalStateException("missing or reordered operation");
        consumed=p.revision;
        switch(p.outputScope) {
            case NONE:return;
            case ORDINARY:case RESET_ADJUSTMENTS:case WITHDRAW:
                parameters=IDENTITY.clone();break;
            case FULL_RESTORE:
                parameters=p.values();break;
            case BASE:break;
            case RGB:
                int[] rgb=p.rgbValues();
                // A malformed saved sibling is not silently replaced by an
                // invented user value. Keep it unexecutable until full restore.
                if(rgb==null)rgb=java.util.Arrays.copyOfRange(p.values(),1,4);
                System.arraycopy(rgb,0,parameters,1,3);break;
            case SINGLE_PARAMETER:parameters[p.cookie]=p.value;break;
            default:throw new AssertionError(p.outputScope);
        }
        parameters[0]=p.baseValue;
        desired=new Frame(p.baseKind,p.baseValue,p.adjustments,p.revision,parameters);
    }
}
