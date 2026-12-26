package research.color;

import java.util.ArrayList;

/** Pure policy state. Registration, numeric user and source generations are
 * supplied at trusted lifecycle ingress. No settings, IPC or color writes. */
public final class ColorPolicyState {
    public enum Source {HDR, GAME, VIDEO, ACCESSIBILITY}
    public static final int HDR_FRAME=1, GAME_HDR=2, VIDEO_STYLE=4, ACCESSIBILITY=8,
        FORCE_DISABLE_EYECARE=16, GAME_EYECARE=32;
    public static final class Token {
        public final Source source; public final int user;
        public final long session, generation;
        private Token(Source s,int u,long e,long g){source=s;user=u;session=e;generation=g;}
    }
    public static final class Snapshot {
        public final int user,knownMask,reasons;
        public final long session,revision;
        public final boolean nativeHdrGuard;
        private Snapshot(int u,long e,long r,int k,int v,boolean guard){
            user=u;session=e;revision=r;knownMask=k;reasons=v;nativeHdrGuard=guard;
        }
        public boolean known(Source s){return (knownMask&(1<<s.ordinal()))!=0;}
        public boolean allKnown(){return user>=0&&knownMask==15;}
        /** Native draw eligibility can rely on a confirmed per-frame guard.
         * This does not make the Java HAL exclusion state known. */
        public boolean nativePolicyKnown(){return user>=0&&nativeHdrGuard&&
            known(Source.GAME)&&known(Source.VIDEO)&&known(Source.ACCESSIBILITY);}
        public boolean nativeLayerHeld(){return !nativePolicyKnown()||
            (reasons&(GAME_HDR|VIDEO_STYLE|ACCESSIBILITY))!=0;}
        public boolean javaHalPolicyKnown(){return user>=0&&
            known(Source.HDR)&&known(Source.GAME)&&known(Source.VIDEO);}
        /** Original game/video/HDR exclusion used before consuming cookies.
         * Force-disable-eyecare is retained as a distinct policy reason. */
        public boolean javaHalDeferred(){return !javaHalPolicyKnown()||
            (reasons&(HDR_FRAME|GAME_HDR|VIDEO_STYLE))!=0;}
        public boolean accessibilityHeld(){return !known(Source.ACCESSIBILITY)||
            (reasons&ACCESSIBILITY)!=0;}
    }
    private int user=-1;
    private long session,revision,generation;
    private boolean nativeHdrGuard;
    private final Token[] tokens=new Token[4];
    private final long[] sequences=new long[4];
    private final int[] reasons=new int[4];
    private int knownMask;
    public synchronized void bind(int numericUser,boolean confirmedNativeHdrGuard){
        if(numericUser<0)throw new IllegalArgumentException("numeric user required");
        advanceSession();user=numericUser;nativeHdrGuard=confirmedNativeHdrGuard;
    }
    public synchronized void invalidate(){advanceSession();user=-1;nativeHdrGuard=false;}
    private void advanceSession(){
        if(session==Long.MAX_VALUE)throw new IllegalStateException("session exhausted");
        ++session;revision=0;knownMask=0;
        for(int i=0;i<4;i++){tokens[i]=null;sequences[i]=0;reasons[i]=0;}
    }
    /** Call only after actual subscription is installed; this alone supplies
     * no initial truth. A trusted subscription replay may use update(). */
    public synchronized Token subscribe(Source source){
        if(user<0)throw new IllegalStateException("unbound");
        if(generation==Long.MAX_VALUE)throw new IllegalStateException("generation exhausted");
        int i=source.ordinal();Token t=new Token(source,user,session,++generation);
        tokens[i]=t;sequences[i]=0;reasons[i]=0;knownMask&=~(1<<i);++revision;return t;
    }
    public synchronized boolean update(Token token,long sourceSequence,int activeReasons){
        if(!owns(token)||sourceSequence<=sequences[token.source.ordinal()])return false;
        int allowed=allowed(token.source);
        if((activeReasons&~allowed)!=0||sourceSequence<=0)return false;
        int i=token.source.ordinal();sequences[i]=sourceSequence;reasons[i]=activeReasons;
        knownMask|=1<<i;++revision;return true;
    }
    public synchronized boolean lost(Token token){
        if(!owns(token))return false;int i=token.source.ordinal();
        tokens[i]=null;sequences[i]=0;reasons[i]=0;knownMask&=~(1<<i);++revision;return true;
    }
    private boolean owns(Token t){return t!=null&&t.user==user&&t.session==session&&
        tokens[t.source.ordinal()]==t;}
    private static int allowed(Source s){switch(s){
        case HDR:return HDR_FRAME;case GAME:return GAME_HDR|FORCE_DISABLE_EYECARE|GAME_EYECARE;
        case VIDEO:return VIDEO_STYLE;default:return ACCESSIBILITY;
    }}
    public synchronized Snapshot snapshot(){
        int active=0;for(int v:reasons)active|=v;
        return new Snapshot(user,session,revision,knownMask,active,nativeHdrGuard);
    }

    /** Static DMS seam, called on the original SF callback thread. Sink work is
     * posted; it must not perform IPC while DMS holds mSyncRoot. The first
     * state becomes known only after a genuine onHdrInfoChanged event. */
    public interface Poster {boolean post(Runnable task);}
    public interface HdrSink {void changed(HdrEvent event);}
    public static final class HdrEvent {
        public final Object owner,displayToken;
        public final long generation,sequence;
        public final int layerCount,flags;
        private HdrEvent(Object o,Object d,long g,long s,int n,int f){
            owner=o;displayToken=d;generation=g;sequence=s;layerCount=n;flags=f;
        }
        public boolean known(){return displayToken!=null&&layerCount>=0;}
        public boolean hdr(){return layerCount>0;}
    }
    public static final class HdrSubscription implements AutoCloseable {
        private final Poster poster;private final HdrSink sink;
        private volatile boolean active=true,failed;
        private HdrSubscription(Poster p,HdrSink s){poster=p;sink=s;}
        private void deliver(HdrEvent event){
            if(!active)return;
            try{if(!poster.post(()->{if(active)sink.changed(event);})){
                failed=true;active=false;
            }}catch(RuntimeException error){failed=true;active=false;}
        }
        public boolean healthy(){return active&&!failed;}
        public void close(){synchronized(HDR_LOCK){active=false;HDR_SUBSCRIBERS.remove(this);}}
    }
    private static final Object HDR_LOCK=new Object();
    private static final ArrayList<HdrSubscription> HDR_SUBSCRIBERS=new ArrayList<>();
    private static HdrEvent latestHdr;
    private static Object hdrOwner;
    private static long hdrGeneration,hdrSequence;
    public static HdrSubscription subscribeHdr(Poster poster,HdrSink sink){
        if(poster==null||sink==null)throw new IllegalArgumentException("poster and sink required");
        HdrSubscription sub=new HdrSubscription(poster,sink);
        synchronized(HDR_LOCK){HDR_SUBSCRIBERS.add(sub);if(latestHdr!=null)sub.deliver(latestHdr);}
        return sub;
    }
    /** DMS listener constructor ingress fences late callbacks from the old
     * source. A lifecycle invalidation carries unknown, never synthetic SDR. */
    public static void beginHdrSource(Object callbackOwner){
        if(callbackOwner==null)return;
        synchronized(HDR_LOCK){
            if(hdrGeneration==Long.MAX_VALUE||hdrSequence==Long.MAX_VALUE)return;
            hdrOwner=callbackOwner;
            latestHdr=new HdrEvent(callbackOwner,null,++hdrGeneration,++hdrSequence,-1,0);
            for(HdrSubscription sub:HDR_SUBSCRIBERS)sub.deliver(latestHdr);
        }
    }
    /** Exact smali signature: publishHdr(Ljava/lang/Object;Ljava/lang/Object;II)V. */
    public static void publishHdr(Object callbackOwner,Object displayToken,int numberOfHdrLayers,int flags){
        if(callbackOwner==null||displayToken==null||numberOfHdrLayers<0)return;
        synchronized(HDR_LOCK){
            if(callbackOwner!=hdrOwner)return;
            if(hdrSequence==Long.MAX_VALUE||hdrGeneration==Long.MAX_VALUE)return;
            if(latestHdr!=null&&latestHdr.displayToken!=null&&latestHdr.displayToken!=displayToken)
                ++hdrGeneration;
            HdrEvent event=new HdrEvent(callbackOwner,displayToken,hdrGeneration,++hdrSequence,numberOfHdrLayers,flags);
            latestHdr=event;
            for(HdrSubscription sub:HDR_SUBSCRIBERS)sub.deliver(event);
        }
    }
}
