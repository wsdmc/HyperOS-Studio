package research.color;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/** Exercises the production codec and Handler owner against a stateful wire peer.
 * Flags describe accepted CPU selection, never a panel render acknowledgement. */
public final class ToolboxStateTest {
    private static int checks;
    private static void yes(boolean condition,String reason){checks++;if(!condition)throw new AssertionError(reason);}
    private static final class Backend {
        int user=-1,selection=0x20,tickets;
    }
    private static final class Peer implements AutoCloseable {
        final Backend backend;
        final long ticket;
        int caps=0x707,extraFlags,changed,replyUser=Integer.MIN_VALUE;
        int begins,policies,replaces,hellos,hardKnown,hardBlocked=1;
        boolean closed,active,known,blocked=true;
        long session,revision,policy;
        int user=-1;
        byte[] pending=new byte[0],lastFrame;
        int offset;
        Peer(Backend state){backend=state;ticket=++state.tickets;}
        final InputStream input=new InputStream(){
            public int read()throws IOException {byte[] one=new byte[1];return read(one,0,1)<0?-1:one[0]&255;}
            public int read(byte[] bytes,int start,int length)throws IOException {
                if(closed||offset==pending.length)return -1;
                int count=Math.min(Math.min(length,7),pending.length-offset);
                System.arraycopy(pending,offset,bytes,start,count);offset+=count;return count;
            }
        };
        final OutputStream output=new OutputStream(){
            public void write(int value)throws IOException {throw new IOException("partial request");}
            public void write(byte[] bytes,int start,int length)throws IOException {
                if(closed||start!=0||length!=120)throw new IOException("invalid request");
                respond(ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN));
            }
        };
        void respond(ByteBuffer request){
            int op=request.getInt(12);
            if(op==1)hellos++;
            else if(op==2){
                begins++;active=true;session=request.getLong(32);user=request.getInt(56);revision=0;policy=0;known=false;blocked=true;
                if(backend.user!=user){backend.user=user;backend.selection=0x20;}
            }else if(op==4){
                policies++;policy=request.getLong(48);known=request.getInt(72)!=0;blocked=request.getInt(76)!=0;
                hardKnown=request.getInt(80);hardBlocked=request.getInt(84);
            }else if(op==3){replaces++;revision=request.getLong(40);lastFrame=request.array().clone();}
            else throw new AssertionError("unexpected upstream operation "+op);
            int flags=(active?1:0)|(known?8:0)|(blocked?16:0)|backend.selection|extraFlags;
            ByteBuffer reply=ByteBuffer.allocate(96).order(ByteOrder.LITTLE_ENDIAN);
            reply.putInt(0,ColorWireTransport.MAGIC).putInt(4,2).putInt(8,96).putLong(16,99).putLong(24,ticket);
            reply.putLong(32,session).putLong(40,revision).putLong(48,policy).putInt(72,caps).putInt(76,flags);
            reply.putInt(84,changed).putInt(88,replyUser==Integer.MIN_VALUE?user:replyUser);
            pending=reply.array();offset=0;
        }
        ColorWireTransport transport()throws IOException{return new ColorWireTransport(input,output,this::close);}
        public void close(){closed=true;}
    }
    private static final class Endpoint extends UnifiedColorAndroidHostTest.Endpoint {
        final Backend backend=new Backend();
        ColorPolicyRuntime runtime;
        Peer peer;
        Endpoint(){health=true;}
        public void observePolicy(int target,Runnable changed){
            policyInvalidated();
            runtime=new ColorPolicyRuntime(target,new ColorPolicyRuntime.Host(){
                public boolean post(Runnable task){return Endpoint.this.post(task);}
                public boolean current(int expected){return user==expected;}
                public boolean accessibility(){return Endpoint.this.accessibility;}
                public void changed(){changed.run();}
            });runtime.start();
        }
        public boolean policyKnown(){return runtime!=null&&runtime.known();}
        public boolean blocked(){return runtime==null||runtime.blocked();}
        public boolean hardPolicyKnown(){return runtime!=null&&runtime.hardKnown();}
        public boolean hardBlocked(){return runtime==null||runtime.hardBlocked();}
        public boolean probeBeforePolicy(){return runtime!=null;}
        public void backendCapabilities(int caps){runtime.backend(caps,true);}
        public boolean toolboxState(int flags){return runtime!=null&&runtime.toolboxState(flags);}
        public void requested(int mode){runtime.requested(mode);}
        public void accessibilityChanged(){runtime.accessibilityChanged();}
        public UnifiedColorEngine.Transport connectTransport()throws IOException{
            peer=new Peer(backend);return peer.transport();
        }
        public void policyInvalidated(){if(runtime!=null)runtime.close();runtime=null;}
        void tick(){yes(delayed.size()==1,"one health task");delayed.remove().run();drain();}
    }
    private static void wire()throws Exception {
        Backend backend=new Backend();backend.selection=0xe0;
        Peer peer=new Peer(backend);ColorWireTransport transport=peer.transport();
        yes(transport.toolboxState()==-1,"initial Hello cannot label another session's source state");
        yes(transport.probe()&&transport.toolboxState()==-1,"pre-Begin probe stays unknown");
        UnifiedColorEngine engine=new UnifiedColorEngine();
        UnifiedColorEngine.Session session=engine.bind(10,UnifiedColorEngineTest.INITIAL,UnifiedColorEngineTest.DEFAULTS);
        yes(transport.begin(session)&&transport.toolboxState()==0x20,"first user Begin publishes known idle");
        backend.selection=0x60;
        yes(transport.probe()&&transport.toolboxState()==0x60,"fresh current Hello publishes accepted game occupancy");
        yes(transport.policy(true,true,true,false)&&peer.hardKnown==1&&peer.hardBlocked==0,
            "game may hold expert without blocking toolbox via hard policy");
        int policies=peer.policies;
        yes(transport.policy(true,true,true,false)&&peer.policies==policies,"stable policy deduplicates");
        yes(transport.policy(true,true,true,true)&&peer.policies==policies+1&&peer.hardBlocked==1,
            "hard blocker changes send even when legacy pause is unchanged");
        yes(transport.toolboxState()==0x60,"hard block never clears accepted occupancy");
        transport.close();
        peer=new Peer(backend);transport=peer.transport();
        yes(transport.begin(session)&&transport.toolboxState()==0x60,"same-user reconnect preserves accepted selection");
        peer.replyUser=11;
        yes(!transport.probe()&&transport.toolboxState()==-1&&peer.closed,"different-user Hello revokes source and channel");
        peer=new Peer(backend);transport=peer.transport();transport.begin(session);peer.caps=0x307;
        yes(!transport.probe()&&peer.closed,"toolbox capability immutable for channel");
        peer=new Peer(backend);transport=peer.transport();transport.begin(session);peer.extraFlags=0x100;
        try{transport.probe();throw new AssertionError("unknown reply flag accepted");}
        catch(IOException expected){yes(peer.closed&&transport.toolboxState()==-1,"malformed flag closes and invalidates");}
        peer=new Peer(backend);transport=peer.transport();transport.begin(session);peer.changed=8;
        yes(transport.probe(),"changed LUT bit 8 accepted");peer.changed=15;
        yes(transport.probe(),"all four native changed bits accepted");peer.changed=16;
        try{transport.probe();throw new AssertionError("unknown changed bit accepted");}
        catch(IOException expected){yes(peer.closed&&transport.toolboxState()==-1,"changed bit 16 closes and invalidates");}
    }
    private static void runtime(){
        ColorPolicyRuntimeTest.Host host=new ColorPolicyRuntimeTest.Host();
        Object source=new Object(),display=new Object();ColorPolicyState.beginHdrSource(source);
        ColorPolicyState.publishHdr(source,display,0,0);
        ColorPolicyRuntime runtime=new ColorPolicyRuntime(10,host);runtime.start();host.drain();runtime.backend(0x707,true);
        yes(runtime.hardKnown()&&!runtime.hardBlocked()&&!runtime.known(),"hard truth independent of missing first toolbox sample");
        yes(runtime.toolboxState(0x20)&&runtime.known()&&!runtime.blocked(),"0x400 overrides legacy absence and needs source sample");
        int callbacks=host.changed;
        yes(!runtime.toolboxState(0x20)&&host.changed==callbacks,"stable sample causes no output callback");
        yes(runtime.toolboxState(0xe0)&&runtime.blocked()&&!runtime.hardBlocked(),"both occupied sources hold expert independently");
        callbacks=host.changed;runtime.requested(19);runtime.requested(27);
        yes(runtime.known()&&runtime.blocked()&&host.changed==callbacks,"native ingress preserves authoritative occupancy until completion");
        runtime.toolboxState(0x20);runtime.toolboxState(-1);yes(!runtime.known()&&runtime.hardKnown(),"channel lost clears only toolbox truth");
        host.user=11;yes(!runtime.toolboxState(0x20)&&!runtime.known(),"old-user source publication ignored");runtime.close();
        host=new ColorPolicyRuntimeTest.Host();runtime=new ColorPolicyRuntime(10,host);runtime.start();host.drain();
        runtime.backend(0x707,false);runtime.toolboxState(0x20);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"HAL toolbox does not invent V1/V2 video route truth");runtime.close();
    }
    private static void host(){
        Object source=new Object(),display=new Object();ColorPolicyState.beginHdrSource(source);ColorPolicyState.publishHdr(source,display,0,0);
        Endpoint endpoint=new Endpoint();UnifiedColorAndroidHost.bindEndpoint(endpoint);UnifiedColorAndroidHost.setupComplete(endpoint.owner);endpoint.drain();
        Peer peer=endpoint.peer;
        yes(peer.begins==1&&endpoint.runtime.known()&&UnifiedColorAndroidHost.ownsExpertRestore(),"hard-known bootstrap reaches Begin without toolbox deadlock");
        yes(peer.replaces==1&&!peer.blocked&&peer.hardBlocked==0,"initial owned expert state delivered");
        int policies=peer.policies,replaces=peer.replaces;
        endpoint.tick();yes(peer.policies==policies&&peer.replaces==replaces,"stable health does not submit output");
        endpoint.backend.selection=0x60;endpoint.tick();
        yes(peer.blocked&&peer.hardKnown==1&&peer.hardBlocked==0&&endpoint.runtime.blocked(),"accepted game selection holds expert only");
        yes(UnifiedColorAndroidHost.binderRequest(26,40,4,10),"expert edit remains owned while occupied");endpoint.drain();
        yes(peer.replaces==replaces,"held expert edit never reaches receiver");
        policies=peer.policies;endpoint.tick();yes(peer.policies==policies,"stable occupied health does not churn policy");
        endpoint.backend.selection=0x20;endpoint.tick();
        yes(!peer.blocked&&peer.replaces==replaces+1&&ByteBuffer.wrap(peer.lastFrame).order(ByteOrder.LITTLE_ENDIAN).getInt(96)==40,
            "occupancy exit applies latest deferred expert value");
        policies=peer.policies;replaces=peer.replaces;int hellos=peer.hellos;
        Object completion=UnifiedColorAndroidHost.captureFeatureRequest(27);endpoint.drain();
        yes(endpoint.runtime.known()&&!peer.blocked&&peer.hellos==hellos,"dispatch entry does not probe before synchronous HAL call");
        UnifiedColorAndroidHost.featureCompleted(completion);endpoint.drain();
        yes(peer.hellos==hellos+1&&peer.policies==policies&&peer.replaces==replaces&&!peer.blocked,
            "repeated video off observes fresh state without pause or replacement");
        completion=UnifiedColorAndroidHost.captureFeatureRequest(19);
        UnifiedColorAndroidHost.featureCompleted(completion);endpoint.drain();
        yes(peer.policies==policies&&peer.replaces==replaces,"repeated game off also keeps expert output stable");
        completion=UnifiedColorAndroidHost.captureFeatureRequest(27);endpoint.drain();
        endpoint.backend.selection=0xa0;UnifiedColorAndroidHost.featureCompleted(completion);endpoint.drain();
        yes(peer.blocked&&peer.hardBlocked==0,"video selection also holds expert without self-block");
        yes(UnifiedColorAndroidHost.binderRequest(26,65,4,10),"expert changes still accepted while video owns output");endpoint.drain();
        yes(peer.replaces==replaces,"video occupancy keeps expert edit deferred");
        completion=UnifiedColorAndroidHost.captureFeatureRequest(27);endpoint.backend.selection=0x20;
        UnifiedColorAndroidHost.featureCompleted(completion);endpoint.drain();
        yes(!peer.blocked&&peer.replaces==replaces+1&&ByteBuffer.wrap(peer.lastFrame).order(ByteOrder.LITTLE_ENDIAN).getInt(96)==65,
            "completion restores latest expert value immediately without health timer");
        endpoint.backend.selection=0xa0;endpoint.tick();
        ColorPolicyState.publishHdr(source,display,1,2);endpoint.drain();
        yes(peer.hardBlocked==1&&endpoint.runtime.blocked(),"HDR hard block propagated while video remains occupied");
        ColorPolicyState.publishHdr(source,display,0,0);endpoint.drain();
        yes(peer.hardBlocked==0&&peer.blocked&&endpoint.runtime.blocked(),"HDR exit preserves accepted video occupancy");
        endpoint.accessibility=true;UnifiedColorAndroidHost.accessibilityChanged(endpoint.owner);
        yes(peer.hardBlocked==1,"accessibility hard block propagated");
        endpoint.accessibility=false;UnifiedColorAndroidHost.accessibilityChanged(endpoint.owner);
        Runnable stale=endpoint.delayed.peek();Object staleCompletion=UnifiedColorAndroidHost.captureFeatureRequest(27);
        UnifiedColorAndroidHost.userChanging(endpoint.owner,11);endpoint.user=11;UnifiedColorAndroidHost.setupComplete(endpoint.owner);endpoint.drain();
        yes(peer.closed&&endpoint.peer!=peer&&endpoint.peer.user==11&&endpoint.runtime.known()&&!endpoint.runtime.blocked(),
            "user change closes old channel and Begin clears previous selection");
        Peer current=endpoint.peer;policies=current.policies;hellos=current.hellos;stale.run();
        UnifiedColorAndroidHost.featureCompleted(staleCompletion);endpoint.drain();
        yes(current.policies==policies&&current.hellos==hellos&&endpoint.delayed.size()==1,
            "stale completion and health cannot publish into new user's source state");
        completion=UnifiedColorAndroidHost.captureFeatureRequest(27);current.replyUser=12;
        UnifiedColorAndroidHost.featureCompleted(completion);endpoint.drain();
        yes(current.closed&&!endpoint.runtime.known()&&!UnifiedColorAndroidHost.ownsExpertRestore(),
            "completion with wrong session user revokes instead of fabricating known idle");
        endpoint.tick();yes(endpoint.runtime.known()&&UnifiedColorAndroidHost.ownsExpertRestore(),"health still recovers a failed completion probe");
        UnifiedColorAndroidHost.observerDetached(endpoint.owner);
    }
    public static void main(String[] args)throws Exception{wire();runtime();host();System.out.println("PASS toolbox Java wire/runtime/host checks="+checks);}
}
