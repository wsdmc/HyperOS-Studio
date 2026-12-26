package research.color;

/** Handler-owned live source subscriptions. A source without an authoritative
 * publisher remains unknown; observing a command is not effective HAL state. */
public final class ColorPolicyRuntime implements AutoCloseable {
    public interface Host {
        boolean post(Runnable task);
        boolean current(int user);
        boolean accessibility() throws Exception;
        void changed();
        /** Called from a producer thread when its Handler cannot accept work.
         * Must only revoke/close transport, never run Android color writes. */
        default void lost(){}
    }
    private final Host host;
    private final ColorPolicyState state=new ColorPolicyState();
    private final int user;
    private ColorPolicyState.Token hdr,accessibility,video;
    private ColorPolicyState.Token game;
    private ColorPolicyState.HdrSubscription hdrSubscription;
    private long hdrGeneration,accessibilitySequence,videoSequence;
    private long gameSequence;
    private boolean noGame19,noVideo27,legacyVideoOnly,toolboxBackend,backendInitialized;
    private int diagnosticMask=-1,diagnosticReasons=-1;
    private volatile boolean active=true;
    public ColorPolicyRuntime(int numericUser,Host target) {
        user=numericUser;host=target;state.bind(user,false);
    }
    public void start() {
        if(!live())return;
        hdr=state.subscribe(ColorPolicyState.Source.HDR);
        hdrSubscription=ColorPolicyState.subscribeHdr(task->{
            if(host.post(task))return true;
            active=false;state.invalidate();host.lost();return false;
        },this::hdrChanged);
        if(!live())return;
        accessibility=state.subscribe(ColorPolicyState.Source.ACCESSIBILITY);
        accessibilityChanged();
    }
    private boolean live(){return active&&host.current(user);}
    private void hdrChanged(ColorPolicyState.HdrEvent event) {
        if(!live()||hdrSubscription==null||!hdrSubscription.healthy())return;
        if(event.generation<hdrGeneration)return;
        if(event.generation!=hdrGeneration||!event.known()) {
            if(hdr!=null)state.lost(hdr);
            hdr=state.subscribe(ColorPolicyState.Source.HDR);hdrGeneration=event.generation;
        }
        if(event.known())state.update(hdr,event.sequence,event.hdr()?ColorPolicyState.HDR_FRAME:0);
        host.changed();
    }
    /** Called only after the original CDS observer registration/setup or its
     * accessibility update has completed on the owning CDS Handler. */
    public void accessibilityChanged() {
        if(!live()||accessibility==null)return;
        try {state.update(accessibility,++accessibilitySequence,
            host.accessibility()?ColorPolicyState.ACCESSIBILITY:0);}
        catch(Exception error){ColorWireTransport.diagnostic("policy-accessibility",error);state.lost(accessibility);accessibility=state.subscribe(ColorPolicyState.Source.ACCESSIBILITY);}
        host.changed();
    }
    /** V1 property subscription has succeeded. Registration alone is unknown.
     * V0 HAL and V2 SurfaceFlinger need their own effective source publishers. */
    public void videoV1Subscribed(){if(live())video=state.subscribe(ColorPolicyState.Source.VIDEO);}
    public void sourcePostFailed(){active=false;state.invalidate();host.lost();}
    /** Capabilities are received from the authenticated current HAL channel.
     * These bits describe an implementation absent for that process lifetime;
     * they are not synthesized from Settings or individual request values. */
    public void backend(int capabilities,boolean onlyLegacyVideo) {
        if(!live())return;
        boolean nextToolbox=(capabilities&UnifiedColorEngine.TOOLBOX_STATE)!=0;
        if(backendInitialized&&noGame19==((capabilities&0x100)!=0)&&noVideo27==((capabilities&0x200)!=0)&&
            toolboxBackend==nextToolbox&&legacyVideoOnly==onlyLegacyVideo)return;
        backendInitialized=true;toolboxBackend=nextToolbox;
        noGame19=(capabilities&0x100)!=0;noVideo27=(capabilities&0x200)!=0;
        legacyVideoOnly=onlyLegacyVideo;
        if(game!=null)state.lost(game);game=state.subscribe(ColorPolicyState.Source.GAME);
        if(noGame19&&!toolboxBackend)state.update(game,++gameSequence,0);
        if(legacyVideoOnly) {
            if(video!=null)state.lost(video);video=state.subscribe(ColorPolicyState.Source.VIDEO);
            if(noVideo27&&!toolboxBackend)state.update(video,++videoSequence,0);
        }
        host.changed();
    }
    /** Authenticated, session-fenced receiver CPU state, not a rendered-frame receipt.
     * Return changes to the owning Handler without reentrant output callbacks. */
    public boolean toolboxState(int flags) {
        if(!live()||!toolboxBackend)return false;
        ColorPolicyState.Snapshot before=state.snapshot();
        boolean known=flags>=0&&(flags&0x20)!=0;
        if(!known) {
            if(game!=null)state.lost(game);game=state.subscribe(ColorPolicyState.Source.GAME);
            if(legacyVideoOnly){if(video!=null)state.lost(video);video=state.subscribe(ColorPolicyState.Source.VIDEO);}
        }else {
            if(game==null)game=state.subscribe(ColorPolicyState.Source.GAME);
            state.update(game,++gameSequence,(flags&0x40)!=0?ColorPolicyState.GAME_HDR:0);
            if(legacyVideoOnly) {
                if(video==null)video=state.subscribe(ColorPolicyState.Source.VIDEO);
                state.update(video,++videoSequence,(flags&0x80)!=0?ColorPolicyState.VIDEO_STYLE:0);
            }
        }
        ColorPolicyState.Snapshot after=state.snapshot();
        return before.knownMask!=after.knownMask||before.reasons!=after.reasons;
    }
    /** Legacy routes lack a synchronous receiver-state publisher and must lose
     * knowledge at ingress. The native toolbox arbitrates each frame itself;
     * its accepted state is refreshed after dispatch, without inventing an
     * unknown interval for every repeated off command. */
    public void requested(int mode) {
        if(!live())return;
        if(toolboxBackend&&(mode==19||(mode==27&&legacyVideoOnly)))return;
        if(mode==19){if(noGame19&&!toolboxBackend)return;if(game!=null)state.lost(game);game=state.subscribe(ColorPolicyState.Source.GAME);}
        else if(mode==27){if(noVideo27&&legacyVideoOnly&&!toolboxBackend)return;if(video!=null)state.lost(video);video=state.subscribe(ColorPolicyState.Source.VIDEO);}
        else return;
        host.changed();
    }
    public void videoV1Changed(String style,String cinema,int maximum) {
        if(!live()||video==null)return;
        Integer value=parse(style,maximum),lut=parse(cinema,1);
        if(value==null||lut==null){state.lost(video);video=state.subscribe(ColorPolicyState.Source.VIDEO);}
        else state.update(video,++videoSequence,(value!=0||lut!=0)?ColorPolicyState.VIDEO_STYLE:0);
        host.changed();
    }
    private static Integer parse(String raw,int maximum) {
        if(raw==null||!raw.matches("0|[1-9][0-9]*"))return null;
        try {int value=Integer.parseInt(raw);return value<=maximum?value:null;}
        catch(NumberFormatException error){return null;}
    }
    public ColorPolicyState.Snapshot snapshot() {
        if(hdrSubscription!=null&&!hdrSubscription.healthy()&&hdr!=null)state.lost(hdr);
        ColorPolicyState.Snapshot value=state.snapshot();
        if(value.knownMask!=diagnosticMask||value.reasons!=diagnosticReasons) {
            diagnosticMask=value.knownMask;diagnosticReasons=value.reasons;
            ColorWireTransport.diagnostic("policy-mask-"+diagnosticMask+"-reasons-"+diagnosticReasons,null);
        }
        return value;
    }
    public boolean known(){return live()&&snapshot().allKnown();}
    public boolean hardKnown(){
        ColorPolicyState.Snapshot s=snapshot();return live()&&s.known(ColorPolicyState.Source.HDR)&&s.known(ColorPolicyState.Source.ACCESSIBILITY);
    }
    public boolean hardBlocked(){return !hardKnown()||(snapshot().reasons&(ColorPolicyState.HDR_FRAME|ColorPolicyState.ACCESSIBILITY))!=0;}
    public boolean healthy(){return live()&&hdrSubscription!=null&&hdrSubscription.healthy();}
    public boolean blocked(){return !live()||snapshot().javaHalDeferred();}
    public void close(){
        active=false;if(hdrSubscription!=null)hdrSubscription.close();state.invalidate();
    }
}
