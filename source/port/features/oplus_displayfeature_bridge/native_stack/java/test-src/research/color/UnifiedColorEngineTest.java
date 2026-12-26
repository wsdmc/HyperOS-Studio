package research.color;

import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public final class UnifiedColorEngineTest {
    static int checks;
    static final int[] INITIAL={3,211,222,233,-12,15,16,-17,230};
    static final int[] DEFAULTS={2,255,255,255,0,0,0,0,220};
    static void yes(boolean value,String reason){checks++;if(!value)throw new AssertionError(reason);}
    static void eq(int[] a,int[] b,String reason){yes(Arrays.equals(a,b),reason+Arrays.toString(a));}
    static final class Receiver implements UnifiedColorEngine.Transport {
        long epoch=1;int attempts,version=2,caps=7,invalidations,begins,probes;boolean fail,wrongEpoch,wrongRevision,reject,throwAfterAccept,beginFail,probeFail;
        UnifiedColorEngine.Session owner;UnifiedColorEngine.Submission stored;Runnable during;
        boolean policyBlocked=true;final java.util.ArrayList<String> events=new java.util.ArrayList<>();
        public int version(){return version;}public int capabilities(){return caps;}public long epoch(){return epoch;}
        public boolean begin(UnifiedColorEngine.Session s){begins++;owner=s;stored=null;return !beginFail;}
        public boolean probe(){probes++;return !probeFail&&epoch>0;}
        public boolean updatePolicy(boolean known,boolean blocked){policyBlocked=!known||blocked;events.add(policyBlocked?"pause":"resume");return true;}
        public void invalidate(UnifiedColorEngine.Session s){invalidations++;owner=null;stored=null;}
        public UnifiedColorEngine.Ack replace(UnifiedColorEngine.Submission s) throws Exception {
            attempts++;
            events.add("replace");
            if(fail)throw new java.io.IOException("before acceptance");
            if(s.session!=owner || s.connectionEpoch!=epoch || (stored!=null&&stored.frame.revision>s.frame.revision))
                return new UnifiedColorEngine.Ack(epoch,s.frame.revision,false);
            if(during!=null){Runnable r=during;during=null;r.run();}
            if(!reject)stored=s;
            if(throwAfterAccept)throw new java.io.IOException("reply lost");
            return new UnifiedColorEngine.Ack(wrongEpoch?epoch+1:epoch,wrongRevision?s.frame.revision+1:s.frame.revision,!reject);
        }
    }
    static UnifiedColorEngine.Session init(UnifiedColorEngine e){
        UnifiedColorEngine.Session s=e.bind(10,INITIAL,DEFAULTS);e.expert(s,10,0,false);return s;
    }
    static void deferredAndRetry() {
        UnifiedColorEngine e=new UnifiedColorEngine();UnifiedColorEngine.Session s=init(e);Receiver r=new Receiver();
        yes(e.connect(r)==UnifiedColorEngine.Delivery.IDLE,"connect");
        yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"initial");
        e.expert(s,8,260,true);e.expert(s,4,30,false);
        int[] expected=INITIAL.clone();expected[4]=30;
        eq(e.desired().parameters(),expected,"deferred gamma stays out");
        yes(e.saved(s)[8]==260,"gamma still saved");
        r.fail=true;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"connection failure");
        e.expert(s,5,25,false);expected[5]=25;r.fail=false;
        yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"retry latest accumulated");
        eq(r.stored.frame.parameters(),expected,"hue retained with saturation");
        e.expert(s,1,155,true);e.expert(s,2,177,false);expected[1]=155;expected[2]=177;
        eq(e.desired().parameters(),expected,"RGB siblings from saved, gamma excluded");
        e.disconnected();r.epoch=2;yes(e.connect(r)==UnifiedColorEngine.Delivery.IDLE,"reconnect");
        yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"replay desired");eq(r.stored.frame.parameters(),expected,"full desired survives reconnect");
        int count=r.attempts;yes(e.flush()==UnifiedColorEngine.Delivery.IDLE&&count==r.attempts,"no redundant send");
        e.expert(s,10,0,false);expected[8]=260;eq(e.desired().parameters(),expected,"explicit restore enables deferred");
        r.throwAfterAccept=true;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"lost acknowledgement");
        r.throwAfterAccept=false;yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"idempotent replacement after lost reply");
    }
    static void resetWithdrawAndPolicy() {
        UnifiedColorEngine e=new UnifiedColorEngine();UnifiedColorEngine.Session s=init(e);Receiver r=new Receiver();e.connect(r);
        e.expert(s,9,0,true);
        yes(e.desired().baseValue==3&&!e.desired().adjustments,"reset does not change current base");
        eq(e.saved(s),DEFAULTS,"reset changes saved defaults");
        e.expert(s,4,44,false);yes(e.desired().parameters()[4]==44&&e.desired().parameters()[8]==220,"partial after reset starts identity");
        e.expert(s,11,0,false);yes(!e.desired().adjustments&&e.saved(s)[4]==44,"withdraw keeps saved");
        e.expert(s,8,250,false);yes(e.desired().parameters()[4]==0,"withdrawn hue not resurrected by gamma");
        e.ordinary(s,2);yes(e.desired().baseValue==307&&!e.desired().adjustments,"ordinary clears layer");
        e.expert(s,10,0,false);yes(e.desired().baseValue==2&&e.desired().parameters()[4]==44,"restore after ordinary");
        e.hold(true);yes(e.flush()==UnifiedColorEngine.Delivery.POLICY_HELD,"accessibility guard");
        e.expert(s,8,265,true);e.hold(false);e.flush();yes(r.stored.frame.parameters()[8]==250,"unhold does not restore deferred");
        e.hold(true);e.expert(s,11,0,false);yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"withdraw allowed under guard");
        s=e.bind(10,null,DEFAULTS);yes(e.expert(s,10,0,false).action==ColorRequestState.Action.NEED_SNAPSHOT,"no invented snapshot");
        e.expert(s,11,0,false);yes(e.desired().baseKind==ColorRequestState.BaseKind.UNKNOWN&&!e.desired().adjustments,"unknown base can release layer");
    }
    static void identityAndQueue() {
        UnifiedColorEngine e=new UnifiedColorEngine();UnifiedColorEngine.Session old=init(e);
        ArrayDeque<Runnable> tasks=new ArrayDeque<>();boolean[] blocked={false};
        ColorIngressQueue q=new ColorIngressQueue(e,tasks::offer,()->blocked[0]);
        yes(q.expert(10,4,25)==ColorIngressQueue.Result.QUEUED,"captured foreground caller");
        yes(q.expert(11,4,25)==ColorIngressQueue.Result.STALE,"background caller rejected");
        e.invalidate();UnifiedColorEngine.Session back=init(e);tasks.remove().run();
        yes(e.desired().parameters()[4]==-12,"queued same-user old token rejected");
        yes(e.expert(old,4,33,false).action==ColorRequestState.Action.STALE,"direct old token rejected");
        q.expert(10,4,30);q.expert(10,8,250);while(!tasks.isEmpty())tasks.remove().run();
        yes(e.desired().parameters()[4]==30&&e.desired().parameters()[8]==250,"FIFO partial merge");
        q.expert(10,8,265);blocked[0]=true;tasks.remove().run();
        yes(e.saved(back)[8]==265&&e.desired().parameters()[8]==250,"policy read at execution");
        ColorIngressQueue failed=new ColorIngressQueue(e,task->false,()->false);
        yes(failed.expert(10,4,66)==ColorIngressQueue.Result.POST_FAILED&&e.saved(back)[4]==30,"failed post does not mutate");
        UnifiedColorEngine other=new UnifiedColorEngine();init(other);
        yes(other.expert(back,4,20,false).action==ColorRequestState.Action.STALE,"cross-instance token rejected");
    }
    static void staleAcksAndCapabilities()throws Exception {
        UnifiedColorEngine e=new UnifiedColorEngine();UnifiedColorEngine.Session s=init(e);Receiver r=new Receiver();
        r.version=1;yes(e.connect(r)==UnifiedColorEngine.Delivery.UNSUPPORTED,"old wire rejected");r.version=2;
        r.caps=3;yes(e.connect(r)==UnifiedColorEngine.Delivery.UNSUPPORTED,"missing receiver policy guard");r.caps=7;e.connect(r);
        r.wrongEpoch=true;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"wrong connection ack");r.wrongEpoch=false;
        r.wrongRevision=true;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"wrong revision ack");r.wrongRevision=false;
        r.reject=true;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"receiver rejected");r.reject=false;
        r.during=()->e.expert(s,4,77,false);yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"old successful ack cannot mark new state sent");
        yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED&&r.stored.frame.parameters()[4]==77,"new state sent");
        e.expert(s,4,78,false);r.during=e::invalidate;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"user switched during call");
        yes(e.flush()==UnifiedColorEngine.Delivery.UNBOUND,"old ack did not bind");
        init(e);e.connect(r);r.epoch++;yes(e.flush()==UnifiedColorEngine.Delivery.RETRY,"connection changed without death callback");
        // A blocking transport call does not hold the engine lock or prevent invalidation.
        init(e);CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        UnifiedColorEngine.Transport slow=new UnifiedColorEngine.Transport(){
            public int version(){return 2;}public int capabilities(){return 7;}public long epoch(){return 8;}
            public boolean begin(UnifiedColorEngine.Session value){return true;}
            public UnifiedColorEngine.Ack replace(UnifiedColorEngine.Submission value)throws Exception {
                entered.countDown();if(!release.await(3,TimeUnit.SECONDS))throw new AssertionError("engine lock held across IPC");
                return new UnifiedColorEngine.Ack(8,value.frame.revision,true);
            }
        };
        e.connect(slow);UnifiedColorEngine.Delivery[] result={null};Thread worker=new Thread(()->result[0]=e.flush());worker.start();
        yes(entered.await(2,TimeUnit.SECONDS),"transport entered");e.invalidate();release.countDown();worker.join(3000);
        yes(!worker.isAlive()&&result[0]==UnifiedColorEngine.Delivery.RETRY,"invalidation survives blocking transport");
    }
    static void invalidState() {
        UnifiedColorEngine e=new UnifiedColorEngine();int[] malformed=INITIAL.clone();malformed[1]=0;
        UnifiedColorEngine.Session s=e.bind(10,malformed,DEFAULTS);
        e.expert(s,0,3,false);e.expert(s,2,177,false);yes(e.flush()==UnifiedColorEngine.Delivery.UNSUPPORTED,"malformed sibling not rendered");
        e.expert(s,10,0,false);yes(e.desired().executable()&&e.desired().parameters()[1]==255,"explicit restore normalizes working copy");
        yes(e.saved(s)[1]==0,"raw persisted value untouched");
        e.expert(s,0,0,false);yes(e.flush()==UnifiedColorEngine.Delivery.UNSUPPORTED,"unproven auto gamut rejected");
        e.expert(s,0,1,false);yes(e.flush()==UnifiedColorEngine.Delivery.UNSUPPORTED,"unproven native gamut rejected");
        int[] exposed=e.desired().parameters();exposed[4]=999;yes(e.desired().parameters()[4]!=999,"immutable queued frame");
        e.ordinary(s,3);yes(e.desired().executable(),"ordinary recovers unsupported expert");
    }
    static void ownershipRevocation()throws Exception {
        UnifiedColorEngine e=new UnifiedColorEngine();init(e);Receiver first=new Receiver();e.connect(first);e.flush();
        init(e);yes(first.invalidations==1&&first.owner==null,"direct same-user bind revokes old lease");
        e.connect(first);Receiver second=new Receiver();e.connect(second);
        yes(first.invalidations==2&&first.owner==null,"new transport revokes old lease");
        e.disconnected();yes(second.invalidations==1&&second.owner==null,"disconnect revokes transport");
        second.beginFail=true;yes(e.connect(second)==UnifiedColorEngine.Delivery.RETRY,"begin refresh failure");
        e.invalidate();yes(second.invalidations==2&&second.owner==null,"failed begin remains cancellable");
        init(e);CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        int[] invalidations={0};UnifiedColorEngine.Transport slow=new UnifiedColorEngine.Transport(){
            public int version(){return 2;}public int capabilities(){return 7;}public long epoch(){return 8;}
            public boolean begin(UnifiedColorEngine.Session value)throws Exception {
                entered.countDown();if(!release.await(3,TimeUnit.SECONDS))throw new AssertionError("begin invalidation did not interrupt");return true;
            }
            public UnifiedColorEngine.Ack replace(UnifiedColorEngine.Submission value){return null;}
            public void invalidate(UnifiedColorEngine.Session value){invalidations[0]++;release.countDown();}
        };
        UnifiedColorEngine.Delivery[] result={null};Thread worker=new Thread(()->result[0]=e.connect(slow));worker.start();
        yes(entered.await(2,TimeUnit.SECONDS),"begin entered before owner readiness");e.invalidate();worker.join(3000);
        yes(!worker.isAlive()&&invalidations[0]==1&&result[0]==UnifiedColorEngine.Delivery.RETRY,"in-flight begin cannot rearm after invalidation");
    }
    public static void main(String[] args)throws Exception {
        deferredAndRetry();resetWithdrawAndPolicy();identityAndQueue();staleAcksAndCapabilities();invalidState();ownershipRevocation();
        System.out.println("PASS unified consumer checks="+checks);
    }
}
