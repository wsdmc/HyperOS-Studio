package research.color;

import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.concurrent.atomic.AtomicBoolean;

/** Real fixed-size protocol-2 codec. Android uses a persistent LocalSocket to
 * the HAL relay; stream tests use the same bytes against the native receiver. */
public final class ColorWireTransport implements UnifiedColorEngine.Transport,Closeable {
    public static final int MAGIC=0x32434644,REQUEST_SIZE=120,REPLY_SIZE=96;
    private static final String[] diagnosticMessages=new String[32];
    private static final long[] diagnosticTimes=new long[32];
    private static int diagnosticNext;
    /** Lifecycle/transport phase only; never includes Settings values or user data. */
    static synchronized void diagnostic(String phase,Throwable error) {
        while(error instanceof java.lang.reflect.InvocationTargetException&&error.getCause()!=null)error=error.getCause();
        String message="phase="+phase+(error==null?"":" failure="+error.getClass().getSimpleName());
        long now=System.nanoTime();
        int slot=-1;
        for(int i=0;i<diagnosticMessages.length;i++)if(message.equals(diagnosticMessages[i])){slot=i;break;}
        if(slot>=0&&now-diagnosticTimes[slot]<30_000_000_000L)return;
        if(slot<0){slot=diagnosticNext;diagnosticNext=(diagnosticNext+1)%diagnosticMessages.length;diagnosticMessages[slot]=message;}
        diagnosticTimes[slot]=now;
        try {Class.forName("android.util.Slog").getMethod("i",String.class,String.class)
            .invoke(null,"Op13ColorHost",message);}
        catch(ReflectiveOperationException|LinkageError ignored){/* Diagnostics never control ownership. */}
    }
    private final InputStream input;
    private final OutputStream output;
    private final Closeable channel;
    private volatile boolean closed;
    private final AtomicBoolean closeStarted=new AtomicBoolean();
    private long epoch,ticket,sessionCounter,wireSession,policyRevision;
    private int capabilities;
    private int toolboxFlags=-1;
    private volatile UnifiedColorEngine.Session owner;
    private boolean known,blocked=true,hardKnown,hardBlocked=true,policyPending;
    public ColorWireTransport(InputStream input,OutputStream output,Closeable channel)throws IOException {
        this.input=input;this.output=output;this.channel=channel;
        try {
            Reply hello=exchange(request(1));
            if(hello.result!=0||(hello.capabilities&7)!=7)throw new IOException("unsupported color receiver");
            epoch=hello.epoch;ticket=hello.ticket;capabilities=hello.capabilities;
        }catch(IOException|RuntimeException error){close();throw error;}
    }
    public static ColorWireTransport connectAndroid()throws Exception {
        Class<?> socketClass=Class.forName("android.net.LocalSocket"),address=Class.forName("android.net.LocalSocketAddress");
        Object socket=socketClass.getConstructor().newInstance();Method close=socketClass.getMethod("close");
        Closeable closer=()->{try{close.invoke(socket);}catch(Exception error){throw new IOException(error);}};
        String phase="connect";
        try {
            Object target=address.getConstructor(String.class).newInstance("op13.color.host.v2");
            socketClass.getMethod("connect",address).invoke(socket,target);
            // Android LocalSocket creates its fd lazily in connect(). setSoTimeout
            // delegates straight to setOption and rejects an uncreated fd.
            phase="timeout";
            socketClass.getMethod("setSoTimeout",int.class).invoke(socket,500);
            phase="hello";
            ColorWireTransport transport=new ColorWireTransport((InputStream)socketClass.getMethod("getInputStream").invoke(socket),
                (OutputStream)socketClass.getMethod("getOutputStream").invoke(socket),closer);
            diagnostic("hello-ready",null);return transport;
        }catch(Exception|LinkageError error){diagnostic(phase,error);closer.close();throw error;}
    }
    public int version(){return 2;}
    public int capabilities(){return capabilities;}
    public long epoch(){return closed?0:epoch;}
    public synchronized int toolboxState(){return closed?-1:toolboxFlags;}
    private void acceptToolbox(Reply reply) {
        if((capabilities&UnifiedColorEngine.TOOLBOX_STATE)!=0&&owner!=null&&
            reply.session==wireSession&&reply.user==owner.user)toolboxFlags=reply.flags&0xe0;
    }
    /** Closing is deliberately outside the exchange monitor: lifecycle ingress
     * can interrupt blocked IO and trigger receiver-side lease revocation. */
    public void close()throws IOException {
        if(!closeStarted.compareAndSet(false,true))return;
        closed=true;
        channel.close();
    }
    public void invalidate(UnifiedColorEngine.Session session) {
        // This instance owns one channel. Also close while Begin has not yet
        // installed its owner, so lifecycle invalidation cannot race its IO.
        try{close();}catch(IOException ignored){/* EOF still follows peer/process death. */}
    }
    private ByteBuffer request(int operation) {
        ByteBuffer bytes=ByteBuffer.allocate(REQUEST_SIZE).order(ByteOrder.LITTLE_ENDIAN);
        bytes.putInt(0,MAGIC).putInt(4,2).putInt(8,REQUEST_SIZE).putInt(12,operation);
        bytes.putLong(16,epoch).putLong(24,ticket).putLong(32,wireSession).putLong(48,policyRevision);
        bytes.putInt(56,owner==null?-1:owner.user).putInt(64,-1).putInt(76,1);
        int[] identity={-1,255,255,255,0,0,0,0,220};
        for(int i=0;i<9;i++)bytes.putInt(80+i*4,identity[i]);return bytes;
    }
    private static final class Reply {
        int result,capabilities,flags,user;long epoch,ticket,session,revision,policy;
    }
    private Reply exchange(ByteBuffer request)throws IOException {
        if(closed)throw new IOException("closed color session");
        try {
            output.write(request.array());output.flush();byte[] raw=new byte[REPLY_SIZE];int offset=0;
            while(offset<raw.length){int count=input.read(raw,offset,raw.length-offset);if(count<0)throw new IOException("color receiver EOF");if(count==0)continue;offset+=count;}
            ByteBuffer b=ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN);
            if(b.getInt(0)!=MAGIC||b.getInt(4)!=2||b.getInt(8)!=REPLY_SIZE||b.getInt(92)!=0||
               b.getInt(12)>0||b.getInt(80)>0||(b.getInt(76)&~255)!=0||(b.getInt(84)&~15)!=0||
               b.getLong(56)<0||b.getLong(64)<b.getLong(56))throw new IOException("invalid color reply");
            Reply reply=new Reply();reply.result=b.getInt(12);reply.epoch=b.getLong(16);reply.ticket=b.getLong(24);
            reply.session=b.getLong(32);reply.revision=b.getLong(40);reply.policy=b.getLong(48);
            reply.capabilities=b.getInt(72);reply.flags=b.getInt(76);reply.user=b.getInt(88);
            if(reply.epoch<=0||reply.ticket<=0||reply.session<0||reply.revision<0||reply.policy<0||
               (request.getInt(12)!=1&&(reply.epoch!=epoch||reply.ticket!=ticket)))throw new IOException("stale color connection");
            if(request.getInt(12)!=1&&(reply.capabilities&0x700)!=(capabilities&0x700))
                throw new IOException("HAL backend capability changed within session");
            if(closed)throw new IOException("closed color session");
            return reply;
        }catch(IOException error){diagnostic("wire-exchange-"+request.getInt(12),error);try{close();}catch(IOException closeError){error.addSuppressed(closeError);}throw error;}
    }
    public synchronized boolean begin(UnifiedColorEngine.Session session)throws IOException {
        if(session==null)throw new IllegalArgumentException("session required");
        if(session!=owner) {
            if(sessionCounter==Long.MAX_VALUE)throw new IOException("session exhausted");
            owner=session;wireSession=++sessionCounter;policyRevision=0;policyPending=false;toolboxFlags=-1;
        }
        Reply reply=exchange(request(2));
        if(reply.result!=0)diagnostic("wire-begin-result-"+reply.result,null);
        // A relay refresh can fail after the receiver accepted Begin. Its
        // accepted policy revision still fences the next retry accurately.
        if(reply.session==wireSession&&reply.user==owner.user){if(reply.policy!=policyRevision)policyPending=false;policyRevision=reply.policy;}
        if(reply.result!=0)return false;
        if(reply.session!=wireSession||reply.user!=owner.user)throw new IOException("wrong begin acknowledgement");
        acceptToolbox(reply);
        // A new Begin must never revive a previously permitted layer before
        // Host has replaced desired for the current policy/user revision.
        return policy(false,true,false,true);
    }
    public boolean updatePolicy(boolean known,boolean blocked)throws IOException{return policy(known,blocked);}
    public boolean updatePolicy(boolean known,boolean blocked,boolean hardKnown,boolean hardBlocked)throws IOException {
        return policy(known,blocked,hardKnown,hardBlocked);
    }
    public synchronized boolean probe()throws IOException {
        Reply reply=exchange(request(1));
        if(reply.result!=0||reply.epoch!=epoch||reply.ticket!=ticket||
            (reply.capabilities&0x700)!=(capabilities&0x700)){
            close();return false;
        }
        // Once Begin was accepted, Hello also detects lost downstream STC.
        if(owner!=null&&((reply.flags&1)==0||reply.session!=wireSession||reply.user!=owner.user)){close();return false;}
        acceptToolbox(reply);
        return true;
    }
    /** Only a trusted current lifecycle/policy owner should call this. Unknown
     * policy suspends output; setting known never proves hardware completion. */
    public boolean policy(boolean known,boolean blocked)throws IOException {return policy(known,blocked,known,blocked);}
    public synchronized boolean policy(boolean known,boolean blocked,boolean hardKnown,boolean hardBlocked)throws IOException {
        if(closed)throw new IOException("closed color session");
        if(owner==null)throw new IOException("unbound color session");
        boolean same=this.known==known&&this.blocked==blocked&&this.hardKnown==hardKnown&&this.hardBlocked==hardBlocked;
        if(same&&policyRevision>0&&!policyPending)return true;
        if(policyRevision==Long.MAX_VALUE)throw new IOException("policy revision exhausted");
        long proposed=same&&policyPending?policyRevision:policyRevision+1;
        ByteBuffer request=request(4);request.putLong(48,proposed).putInt(72,known?1:0).putInt(76,blocked?1:0);
        if((capabilities&UnifiedColorEngine.TOOLBOX_STATE)!=0)
            request.putInt(80,hardKnown?1:0).putInt(84,hardBlocked?1:0);
        Reply reply=exchange(request);
        boolean matches=reply.session==wireSession&&reply.user==owner.user&&reply.policy==proposed&&
            ((reply.flags&8)!=0)==known&&((reply.flags&16)!=0)==blocked;
        if(matches) {
            this.known=known;this.blocked=blocked;this.hardKnown=hardKnown;this.hardBlocked=hardBlocked;
            policyRevision=proposed;policyPending=reply.result!=0;acceptToolbox(reply);
        }
        if(reply.result!=0){diagnostic("wire-policy-result-"+reply.result,null);return false;}
        if(!matches)throw new IOException("wrong policy acknowledgement");
        return true;
    }
    public synchronized UnifiedColorEngine.Ack replace(UnifiedColorEngine.Submission submission)throws IOException {
        if(submission.session!=owner||submission.connectionEpoch!=epoch)return new UnifiedColorEngine.Ack(epoch,submission.frame.revision,false);
        ColorOutputState.Frame frame=submission.frame;ByteBuffer request=request(3);
        int kind=frame.baseKind==ColorRequestState.BaseKind.UNKNOWN?0:frame.baseKind==ColorRequestState.BaseKind.ORDINARY?1:2;
        request.putLong(40,frame.revision).putInt(60,kind).putInt(64,frame.baseValue).putInt(68,frame.adjustments?1:0);
        int[] values=frame.parameters();for(int i=0;i<9;i++)request.putInt(80+4*i,values[i]);
        Reply reply=exchange(request);
        boolean accepted=reply.result==0&&reply.session==wireSession&&reply.user==owner.user&&
            reply.revision==frame.revision&&reply.policy==policyRevision;
        if(!accepted)diagnostic("wire-replace-result-"+reply.result,null);
        if(accepted)acceptToolbox(reply);
        return new UnifiedColorEngine.Ack(reply.epoch,reply.revision,accepted);
    }
}
