package research.color;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayDeque;
import java.util.Arrays;

/** Exercises the real wire codec and actual host health tasks without Android or sleeps. */
public final class ColorHostReconnectTest {
    private static final int[] DEFAULTS = {2,255,255,255,0,0,0,0,220};
    private static int checks;

    private static void check(boolean value,String message) {
        checks++;
        if(!value)throw new AssertionError(message);
    }

    /** Deterministic protocol peer; all transport close/probe behavior is production code. */
    private static final class Peer {
        final long epoch;
        ByteArrayInputStream pending = new ByteArrayInputStream(new byte[0]);
        boolean eofNextHello,closed,known,blocked=true,hardKnown,hardBlocked=true;
        long session,policy,revision;
        int user=-1,requests,hellos,replaces,resumes,baseKind,baseValue,adjustments;
        int[] parameters;

        Peer(long epoch) {this.epoch=epoch;}

        final InputStream input = new InputStream() {
            @Override public int read() {return pending.read();}
            @Override public int read(byte[] bytes,int offset,int length) {
                return pending.read(bytes,offset,length);
            }
        };

        final OutputStream output = new OutputStream() {
            @Override public void write(int value)throws IOException {
                throw new IOException("unexpected one-byte request");
            }
            @Override public void write(byte[] bytes)throws IOException {
                check(!closed,"no request may reach a closed peer");
                check(bytes.length==ColorWireTransport.REQUEST_SIZE,"fixed request size");
                ByteBuffer request=ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN);
                int operation=request.getInt(12);
                requests++;
                if(operation==1) {
                    hellos++;
                    if(eofNextHello) {
                        eofNextHello=false;
                        pending=new ByteArrayInputStream(new byte[0]);
                        return; // Real ColorWireTransport.exchange observes EOF and closes.
                    }
                }else if(operation==2) {
                    session=request.getLong(32);user=request.getInt(56);
                    policy=0;known=false;blocked=true;hardKnown=false;hardBlocked=true;
                }else if(operation==3) {
                    check(session>0&&request.getLong(32)==session&&request.getInt(56)==user,
                            "replacement must belong to the current fenced user");
                    check(request.getLong(48)==policy,"replacement must use acknowledged policy");
                    check(blocked,"replacement must arrive before policy unpause");
                    revision=request.getLong(40);baseKind=request.getInt(60);
                    baseValue=request.getInt(64);adjustments=request.getInt(68);
                    parameters=new int[9];
                    for(int i=0;i<parameters.length;i++)parameters[i]=request.getInt(80+4*i);
                    replaces++;
                }else if(operation==4) {
                    policy=request.getLong(48);known=request.getInt(72)!=0;
                    blocked=request.getInt(76)!=0;hardKnown=request.getInt(80)!=0;
                    hardBlocked=request.getInt(84)!=0;
                    if(!blocked) {
                        check(known&&hardKnown&&!hardBlocked,"output requires known unblocked hard policy");
                        check(parameters!=null,"fresh connection must replace desired before unpause");
                        resumes++;
                    }
                }else throw new IOException("unexpected operation "+operation);

                ByteBuffer reply=ByteBuffer.allocate(ColorWireTransport.REPLY_SIZE)
                        .order(ByteOrder.LITTLE_ENDIAN);
                reply.putInt(0,ColorWireTransport.MAGIC).putInt(4,2)
                        .putInt(8,ColorWireTransport.REPLY_SIZE).putInt(12,0);
                reply.putLong(16,epoch).putLong(24,epoch).putLong(32,session)
                        .putLong(40,revision).putLong(48,policy);
                reply.putInt(72,UnifiedColorEngine.REQUIRED|UnifiedColorEngine.TOOLBOX_STATE)
                        .putInt(76,(session>0?1:0)|(known?8:0)|(blocked?16:0)|0x20)
                        .putInt(88,user);
                pending=new ByteArrayInputStream(reply.array());
            }
        };
    }

    private static final class Endpoint implements UnifiedColorAndroidHost.Endpoint {
        final Object service=new Object();
        final ArrayDeque<Runnable> posted=new ArrayDeque<>(),delayed=new ArrayDeque<>();
        int[] saved={3,255,255,255,0,0,0,0,220};
        int user,connects,connectFailures,refreshes,snapshotReads,policyCallbacks;
        boolean hdr;
        Peer peer;
        ColorWireTransport transport;
        Runnable changed;

        @Override public Object owner() {return service;}
        @Override public boolean enabled() {return true;}
        @Override public boolean post(Runnable task) {return posted.offer(task);}
        @Override public boolean onHandler() {return true;}
        @Override public int currentUser() {return user;}
        @Override public int scheme(int target) {check(target==user,"scheme user");return 4;}
        @Override public int[] defaults() {return DEFAULTS.clone();}
        @Override public int[] snapshot(int target,int[] defaults) {
            check(target==user,"snapshot user");snapshotReads++;return saved.clone();
        }
        @Override public boolean policyKnown() {return true;}
        @Override public boolean blocked() {return hdr;}
        @Override public boolean hardPolicyKnown() {return true;}
        @Override public boolean hardBlocked() {return hdr;}
        @Override public boolean accessibility() {return false;}
        @Override public void requestMode(int target,int mode) {check(target==user,"request user");}
        @Override public int temperature(int target) {return 2;}
        @Override public void ordinaryTemperature(int target,int scheme,int value) {
            throw new AssertionError("expert scenarios must not send ordinary temperature");
        }
        @Override public void clearOrdinaryTemperature(int target) {check(target==user,"temperature user");}
        @Override public void observePolicy(int target,Runnable callback) {
            check(target==user,"policy subscription user");
            changed=()->{policyCallbacks++;callback.run();};
        }
        @Override public boolean healthChecksEnabled() {return true;}
        @Override public boolean postDelayed(Runnable task,long delay) {
            check(delay==2000,"actual host schedules 2000 ms health intervals");
            return delayed.offer(task);
        }
        @Override public void removeCallbacks(Runnable task) {delayed.remove(task);}
        @Override public boolean refreshPolicyRoute(int target,Runnable callback) {
            check(target==user,"health route user");refreshes++;return false;
        }
        @Override public UnifiedColorEngine.Transport connectTransport()throws IOException {
            connects++;
            if(connectFailures>0) {connectFailures--;throw new IOException("injected connection failure");}
            Peer next=new Peer(connects);
            ColorWireTransport connected=new ColorWireTransport(next.input,next.output,()->next.closed=true);
            peer=next;transport=connected;return connected;
        }
        void drain() {while(!posted.isEmpty())posted.remove().run();}
        void tick() {
            check(delayed.size()==1,"exactly one live health task before tick");
            delayed.remove().run();drain();
            check(delayed.size()==1,"exactly one live health task after tick");
        }
        void request(int cookie,int value) {
            saved[cookie]=value;
            check(UnifiedColorAndroidHost.binderRequest(26,value,cookie,user),"armed expert request consumed");
            drain();
        }
    }

    private static Endpoint start() {
        Endpoint endpoint=new Endpoint();
        UnifiedColorAndroidHost.bindEndpoint(endpoint);
        UnifiedColorAndroidHost.setupComplete(endpoint.service);
        endpoint.drain();
        check(endpoint.connects==1&&UnifiedColorAndroidHost.ownsExpertRestore(),"initial expert session armed");
        check(endpoint.delayed.size()==1,"initial health task scheduled");
        return endpoint;
    }

    private static void assertExpert(Endpoint endpoint,int[] expected) {
        check(UnifiedColorAndroidHost.ownsExpertRestore(),"reconnected host must be armed");
        check(endpoint.peer.baseKind==2&&endpoint.peer.baseValue==expected[0]&&endpoint.peer.adjustments==1,
                "replacement must preserve expert base and adjustments");
        check(Arrays.equals(endpoint.peer.parameters,expected),
                "replacement must replay current P3/RGB/gamma: "+Arrays.toString(endpoint.peer.parameters));
        check(endpoint.peer.known&&!endpoint.peer.blocked&&endpoint.peer.hardKnown&&!endpoint.peer.hardBlocked,
                "accepted replacement may resume only with known unblocked policy");
    }

    private static void eofRecoversAndReplaysCurrentDesired() {
        Endpoint endpoint=start();
        endpoint.request(0,2);endpoint.request(1,185);endpoint.request(2,205);
        endpoint.request(3,225);endpoint.request(8,257);
        int[] desired=endpoint.saved.clone();
        Peer oldPeer=endpoint.peer;ColorWireTransport oldTransport=endpoint.transport;
        int reads=endpoint.snapshotReads;
        oldPeer.eofNextHello=true;
        endpoint.tick();
        check(oldPeer.closed&&oldTransport.epoch()==0,"EOF closes real wire transport");
        check(endpoint.connects==2,"EOF must reconnect within the detecting health tick");
        check(endpoint.transport!=oldTransport,"EOF recovery installs a fresh transport");
        check(endpoint.refreshes==1,"failed probe must still reach route refresh");
        check(endpoint.snapshotReads==reads,"reconnect must preserve already consumed current desired");
        check(endpoint.policyCallbacks==0,"EOF recovery must not require an external policy callback");
        assertExpert(endpoint,desired);
        int replacements=endpoint.peer.replaces,resumes=endpoint.peer.resumes;
        endpoint.tick();
        check(endpoint.connects==2&&endpoint.peer.replaces==replacements&&endpoint.peer.resumes==resumes,
                "following healthy tick must not reconnect or reapply unchanged output");
        System.out.println("PASS EOF: detecting tick reconnects and replays P3/RGB/gamma without external callback");
    }

    private static void alreadyClosedRecoversOnNextTick()throws IOException {
        Endpoint endpoint=start();
        Peer oldPeer=endpoint.peer;ColorWireTransport oldTransport=endpoint.transport;
        int requests=oldPeer.requests;
        oldTransport.close();
        endpoint.tick();
        check(endpoint.connects==2&&oldPeer.requests==requests,"already closed channel must reconnect without probing IO");
        check(endpoint.policyCallbacks==0,"closed-channel recovery needs no external callback");
        assertExpert(endpoint,endpoint.saved);
        System.out.println("PASS closed channel: next health tick restores output");
    }

    private static void repeatedConnectionFailuresRetryAndReloadSaved() {
        Endpoint endpoint=start();
        Peer oldPeer=endpoint.peer;
        oldPeer.eofNextHello=true;endpoint.connectFailures=2;
        endpoint.tick();
        check(endpoint.connects==2&&!UnifiedColorAndroidHost.ownsExpertRestore(),"first reconnect failure remains unarmed");
        int oldRequests=oldPeer.requests;
        endpoint.saved=new int[]{2,171,191,211,0,0,0,0,249};
        check(!UnifiedColorAndroidHost.binderRequest(26,249,8,endpoint.user),"unarmed UI request stays on stock path");
        int reads=endpoint.snapshotReads;
        endpoint.tick();
        check(endpoint.connects==3&&!UnifiedColorAndroidHost.ownsExpertRestore(),"second reconnect failure is retried next tick");
        endpoint.tick();
        check(endpoint.connects==4,"later healthy receiver must be connected after consecutive failures");
        check(oldPeer.requests==oldRequests,"later retries must not read the closed peer");
        check(endpoint.snapshotReads==reads+1,"unarmed UI changes must reload current explicit-user snapshot");
        check(endpoint.policyCallbacks==0,"connection failure recovery needs no external callback");
        assertExpert(endpoint,endpoint.saved);
        System.out.println("PASS consecutive connect failures: retry continues and reloads current saved expert state");
    }

    private static void hdrRemainsBlockedAcrossReconnect() {
        Endpoint endpoint=start();
        endpoint.hdr=true;endpoint.peer.eofNextHello=true;
        endpoint.tick();
        check(endpoint.connects==2&&UnifiedColorAndroidHost.ownsExpertRestore(),"HDR permits a fenced connection");
        check(endpoint.peer.known&&endpoint.peer.blocked&&endpoint.peer.hardKnown&&endpoint.peer.hardBlocked,
                "reconnected receiver must preserve known HDR hard block");
        check(endpoint.peer.replaces==0&&endpoint.peer.resumes==0,"HDR reconnect must not send or unpause expert output");
        endpoint.tick();
        check(endpoint.connects==2&&endpoint.peer.replaces==0&&endpoint.peer.resumes==0,
                "healthy retry must not invent HDR exit");
        check(endpoint.policyCallbacks==0,"HDR hold test uses no external recovery callback");
        endpoint.hdr=false;endpoint.changed.run();
        assertExpert(endpoint,endpoint.saved);
        System.out.println("PASS HDR: reconnect stays blocked; explicit HDR exit restores desired");
    }

    private static void staleUserHealthTaskCannotReacquire() {
        Endpoint endpoint=start();
        endpoint.peer.eofNextHello=true;endpoint.connectFailures=1;
        endpoint.tick();
        Runnable oldTask=endpoint.delayed.peek();
        int connects=endpoint.connects;
        UnifiedColorAndroidHost.userChanging(endpoint.service,10);
        endpoint.user=10;endpoint.saved=new int[]{2,151,181,201,0,0,0,0,238};
        check(endpoint.delayed.isEmpty(),"user transition cancels old health task");
        oldTask.run();
        check(endpoint.connects==connects&&endpoint.delayed.isEmpty()&&!UnifiedColorAndroidHost.ownsExpertRestore(),
                "old task cannot reconnect before new-user setup");
        UnifiedColorAndroidHost.setupComplete(endpoint.service);endpoint.drain();
        assertExpert(endpoint,endpoint.saved);
        check(endpoint.peer.user==10,"new connection fenced to new numeric user");
        Runnable newTask=endpoint.delayed.peek();
        check(newTask!=oldTask,"new lifecycle owns a different health task");
        connects=endpoint.connects;int requests=endpoint.peer.requests,refreshes=endpoint.refreshes;
        oldTask.run();
        check(endpoint.connects==connects&&endpoint.peer.requests==requests&&endpoint.refreshes==refreshes,
                "old task cannot probe, reconnect or refresh new-user state");
        check(endpoint.delayed.size()==1&&endpoint.delayed.peek()==newTask,"old task cannot replace or duplicate new timer");
        check(endpoint.policyCallbacks==0,"user lifecycle recovery needs no policy callback");
        endpoint.tick();
        check(endpoint.peer.user==10&&UnifiedColorAndroidHost.ownsExpertRestore(),"new-user health task remains functional");
        System.out.println("PASS user lifecycle: stale health task cannot revive previous user or disturb new timer");
    }

    public static void main(String[] args)throws Exception {
        eofRecoversAndReplaysCurrentDesired();
        alreadyClosedRecoversOnNextTick();
        repeatedConnectionFailuresRetryAndReloadSaved();
        hdrRemainsBlockedAcrossReconnect();
        staleUserHealthTaskCannotReacquire();
        System.out.println("PASS ColorHostReconnectTest checks="+checks+"; actual ColorWireTransport, no Android access");
    }
}
