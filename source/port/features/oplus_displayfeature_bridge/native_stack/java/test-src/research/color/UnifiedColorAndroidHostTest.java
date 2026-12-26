package research.color;

import java.util.ArrayDeque;

public final class UnifiedColorAndroidHostTest {
    static int checks;
    static void yes(boolean condition,String reason){checks++;if(!condition)throw new AssertionError(reason);}
    static class Endpoint implements UnifiedColorAndroidHost.Endpoint {
        final Object owner=new Object();final ArrayDeque<Runnable> queue=new ArrayDeque<>();
        final ArrayDeque<Runnable> delayed=new ArrayDeque<>();boolean health,rejectDelayed;
        int user=10,scheme=4,reads,requested,composition=-99,temperature=2,temperatureWrites,lastTemperature=-1,lastScheme=-1,observed=-1,cleared,neutralWrites,lastTemperatureMode=-1;
        UnifiedColorEngineTest.Receiver receiver;
        boolean enabled=true,policyKnown=true,blocked,accessibility,onHandler=true;
        int[] raw=UnifiedColorEngineTest.INITIAL.clone();Runnable onRead;
        public Object owner(){return owner;}public boolean enabled(){return enabled;}
        public boolean onHandler(){return onHandler;}
        public boolean post(Runnable task){return queue.offer(task);}public int currentUser(){return user;}
        public boolean postDelayed(Runnable task,long delay){return health&&!rejectDelayed&&delayed.offer(task);}
        public boolean healthChecksEnabled(){return health;}
        public void removeCallbacks(Runnable task){delayed.remove(task);}
        public int scheme(int target){if(target!=user)throw new AssertionError("wrong snapshot user");return scheme;}
        public int temperature(int target){if(target!=user)throw new AssertionError("wrong cold/warm user");return temperature;}
        public void ordinaryTemperature(int target,int selected,int value){
            if(target!=user)throw new AssertionError("cold/warm crossed users");
            if(UnifiedColorAndroidHost.ownsSchemeChange() && (receiver==null||receiver.stored==null||receiver.stored.frame.adjustments))
                throw new AssertionError("ordinary cold/warm preceded expert withdrawal acknowledgement");
            temperatureWrites++;lastTemperature=value;lastScheme=selected;lastTemperatureMode=UnifiedColorAndroidHost.TEMPERATURE_MODE;
        }
        public void clearOrdinaryTemperature(int target){
            if(target!=user)throw new AssertionError("neutral temperature crossed users");
            neutralWrites++;lastTemperature=UnifiedColorAndroidHost.TEMPERATURE_NEUTRAL;
            lastTemperatureMode=UnifiedColorAndroidHost.TEMPERATURE_MODE;
        }
        public void observe(int target){observed=target;}
        public void clearObserver(){cleared++;}
        public int[] defaults(){return UnifiedColorEngineTest.DEFAULTS.clone();}
        public int[] snapshot(int target,int[] defaults){
            if(target!=user)throw new AssertionError("snapshot not explicitly owned");reads++;
            if(onRead!=null){Runnable r=onRead;onRead=null;r.run();}return raw==null?null:raw.clone();
        }
        public boolean policyKnown(){return policyKnown;}public boolean blocked(){return blocked;}
        public boolean accessibility(){return accessibility;}
        public void requestMode(int target,int mode){
            if(target!=user)throw new AssertionError("output crossed users");requested=mode;
            composition=UnifiedColorAndroidHost.composition(owner,accessibility?0:mode,-1);
        }
        void drain(){while(!queue.isEmpty())queue.remove().run();}
    }
    static final class RuntimeEndpoint extends Endpoint {
        ColorPolicyRuntime runtime;boolean legacy=true,subscribedLegacy=true;int subscriptions,connects;
        public void observePolicy(int target,Runnable changed) {
            policyInvalidated();subscriptions++;subscribedLegacy=legacy;
            runtime=new ColorPolicyRuntime(target,new ColorPolicyRuntime.Host(){
                public boolean post(Runnable task){return RuntimeEndpoint.this.post(task);}
                public boolean current(int expected){return user==expected;}
                public boolean accessibility(){return RuntimeEndpoint.this.accessibility;}
                public void changed(){changed.run();}
            });runtime.start();
        }
        public boolean policyKnown(){return runtime!=null&&runtime.known();}
        public boolean blocked(){return runtime==null||runtime.blocked();}
        public boolean probeBeforePolicy(){return runtime!=null;}
        public void backendCapabilities(int caps){runtime.backend(caps,legacy);}
        public UnifiedColorEngine.Transport connectTransport(){connects++;return receiver;}
        public boolean refreshPolicyRoute(int target,Runnable changed){
            if(runtime!=null&&runtime.healthy()&&legacy==subscribedLegacy)return false;
            observePolicy(target,changed);return true;
        }
        public void policyInvalidated(){if(runtime!=null)runtime.close();runtime=null;}
    }
    static UnifiedColorEngineTest.Receiver bind(Endpoint e) {
        UnifiedColorAndroidHost.bindEndpoint(e);UnifiedColorAndroidHost.setupComplete(e.owner);
        UnifiedColorEngineTest.Receiver r=new UnifiedColorEngineTest.Receiver();
        e.receiver=r;
        UnifiedColorAndroidHost.installTransport(e.owner,r);return r;
    }
    public static void main(String[] args) {
        Endpoint e=new Endpoint();UnifiedColorAndroidHost.bindEndpoint(e);
        yes(!UnifiedColorAndroidHost.binderRequest(26,2,0,10),"unarmed owner does not swallow input");
        UnifiedColorAndroidHost.setupComplete(e.owner);
        yes(UnifiedColorAndroidHost.status()==UnifiedColorAndroidHost.Status.NO_TRANSPORT,"setup is not transport success");
        UnifiedColorEngineTest.Receiver r=new UnifiedColorEngineTest.Receiver();e.receiver=r;UnifiedColorAndroidHost.installTransport(e.owner,r);
        yes(r.stored!=null&&r.stored.frame.parameters()[0]==3,"setup uses owned snapshot");
        yes(e.requested==301&&e.composition==7,"sRGB force");
        UnifiedColorAndroidHost.binderRequest(26,2,0,10);e.drain();yes(e.composition==9,"P3 force");
        yes(UnifiedColorAndroidHost.composition(e.owner,303,-1)==0,"explicit ordinary restore");
        yes(UnifiedColorAndroidHost.composition(e.owner,303,-1)==0,"retry does not forget restore");
        yes(UnifiedColorAndroidHost.composition(e.owner,303,12)==12,"preserve stock nonnegative mapping");
        e.accessibility=true;yes(UnifiedColorAndroidHost.composition(e.owner,301,-1)==0,"accessibility beats expert even same effective integer");e.accessibility=false;
        int reads=e.reads;UnifiedColorAndroidHost.setupComplete(e.owner);yes(e.reads==reads&&r.stored.frame.baseValue==2,"repeated setup does not reread or overwrite live requests");
        yes(!UnifiedColorAndroidHost.binderRequest(3,0,0,10),"other modes keep original path");
        int oldAttempts=r.attempts;
        yes(UnifiedColorAndroidHost.binderRequest(26,3,0,11),"background request consumed as stale");e.drain();yes(r.attempts==oldAttempts,"background request cannot reach receiver");
        UnifiedColorAndroidHost.binderRequest(26,3,0,10);
        UnifiedColorAndroidHost.userChanging(e.owner,11);e.user=11;UnifiedColorAndroidHost.setupComplete(e.owner);e.drain();
        yes(r.owner.user==11&&r.stored.frame.baseValue==3,"new session gets own snapshot");
        UnifiedColorAndroidHost.userChanging(e.owner,10);e.user=10;UnifiedColorAndroidHost.setupComplete(e.owner);
        yes(r.owner.user==10,"same user return creates new lease");
        e=new Endpoint();e.onRead=()->{};Endpoint stale=e;
        e.onRead=()->UnifiedColorAndroidHost.userChanging(stale.owner,11);
        UnifiedColorAndroidHost.bindEndpoint(e);UnifiedColorAndroidHost.setupComplete(e.owner);
        yes(UnifiedColorAndroidHost.status()==UnifiedColorAndroidHost.Status.STALE,"switch during snapshot invalidates result");
        e=new Endpoint();e.policyKnown=false;r=bind(e);
        yes(r.owner==null&&!UnifiedColorAndroidHost.ownsExpertRestore(),"unknown policy cannot arm interception");
        e=new Endpoint();e.enabled=false;r=bind(e);
        yes(r.owner==null&&!UnifiedColorAndroidHost.ownsExpertRestore(),"disabled helper cannot arm");
        e=new Endpoint();e.raw=null;r=bind(e);
        yes(r.stored==null,"malformed snapshot does not fabricate output");
        e=new Endpoint();e.onHandler=false;r=bind(e);
        yes(r.owner==null&&UnifiedColorAndroidHost.status()==UnifiedColorAndroidHost.Status.ERROR,"wrong thread cannot bind snapshot or transport");
        e=new Endpoint();r=bind(e);Object observer=UnifiedColorAndroidHost.captureObserver(e.owner);
        yes(e.observed==10,"ordinary observer registration uses numeric user");
        yes(!UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"expert_data"),"database writes do not fabricate full expert restores");
        e.scheme=2;e.temperature=37;
        yes(UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode"),"armed ordinary UI event admitted");
        e.drain();yes(e.requested==307&&e.composition==0&&!r.stored.frame.adjustments,"expert to ordinary clears force and withdraws adjustments");
        yes(e.lastScheme==2&&e.lastTemperature==37,"ordinary cold/warm uses its independent exit");
        yes(e.lastTemperatureMode==23,"ordinary temperature uses bridge independent mode23");
        e.temperature=83;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_color_level");e.drain();
        yes(e.lastTemperature==83&&r.stored.frame.parameters()[1]==255,"cold/warm does not modify expert RGB");
        int neutral=e.neutralWrites;Endpoint expertReturn=e;
        r.during=()->yes(expertReturn.lastTemperature==2,"ordinary PCC neutralized before expert replacement is submitted");
        e.scheme=4;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode");e.drain();
        yes(r.stored.frame.adjustments&&r.stored.frame.parameters()[1]==UnifiedColorEngineTest.INITIAL[1],"expert return restores saved RGB");
        yes(e.neutralWrites==neutral+1&&e.lastTemperatureMode==23,"expert return clears only independent ordinary temperature");
        UnifiedColorAndroidHost.binderRequest(26,30,4,10);e.drain();
        yes(e.neutralWrites==neutral+1,"expert parameter updates do not duplicate neutral requests");
        int writes=e.temperatureWrites;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_color_level");e.drain();
        yes(e.temperatureWrites==writes,"ordinary temperature change while expert does not invoke ordinary exit");
        e.scheme=1;writes=e.temperatureWrites;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode");
        UnifiedColorAndroidHost.userChanging(e.owner,11);e.user=11;e.temperature=121;UnifiedColorAndroidHost.setupComplete(e.owner);e.drain();
        yes(r.owner.user==11&&e.temperatureWrites==writes+1&&e.lastTemperature==121,"queued old-user work is rejected before cold/warm exit");
        UnifiedColorAndroidHost.userChanging(e.owner,10);e.user=10;UnifiedColorAndroidHost.setupComplete(e.owner);
        int attempts=r.attempts;e.scheme=3;
        yes(UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode"),"old registration consumed after same-user return");e.drain();
        yes(r.attempts==attempts,"same numeric user cannot resurrect old observer generation");
        Object fresh=UnifiedColorAndroidHost.captureObserver(e.owner);e.blocked=true;e.temperature=99;
        writes=e.temperatureWrites;UnifiedColorAndroidHost.settingsChanged(e.owner,fresh,"screen_optimize_mode");e.drain();
        yes(e.temperatureWrites==writes,"HDR blocks cold/warm output");e.blocked=false;
        UnifiedColorAndroidHost.observerDetached(e.owner);yes(e.cleared==1,"teardown clears observer instance after stock unregister");
        r.fail=true;UnifiedColorAndroidHost.settingsChanged(e.owner,fresh,"screen_optimize_mode");e.drain();
        yes(!UnifiedColorAndroidHost.ownsSchemeChange()&&e.requested==301&&e.lastTemperature==99,"failed transport disarms and restores captured ordinary command");
        yes(!UnifiedColorAndroidHost.settingsChanged(e.owner,fresh,"screen_optimize_mode"),"unarmed observer leaves stock path available");
        e=new Endpoint();e.scheme=1;e.temperature=1;r=bind(e);observer=UnifiedColorAndroidHost.captureObserver(e.owner);
        e.scheme=4;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode");e.drain();
        yes(e.lastTemperature==2&&r.stored.frame.adjustments,"warm ordinary to expert removes ordinary PCC");
        e=new Endpoint();e.scheme=3;e.temperature=3;r=bind(e);observer=UnifiedColorAndroidHost.captureObserver(e.owner);
        e.scheme=4;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode");e.drain();
        yes(e.lastTemperature==2&&r.stored.frame.adjustments,"cool ordinary to expert removes ordinary PCC");
        e=new Endpoint();r=bind(e);observer=UnifiedColorAndroidHost.captureObserver(e.owner);
        UnifiedColorEngine.Session sameSession=r.owner;neutral=e.neutralWrites;
        r.fail=true;UnifiedColorAndroidHost.binderRequest(26,45,4,10);e.drain();
        yes(!UnifiedColorAndroidHost.ownsSchemeChange(),"expert delivery failure revokes interception");
        e.scheme=1;e.temperature=1;e.ordinaryTemperature(10,1,1);
        yes(!UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode")&&e.lastTemperature==1,"unarmed stock path can change ordinary temperature");
        e.scheme=4;r.fail=false;r.epoch++;
        Endpoint reconnect=e;r.during=()->yes(reconnect.lastTemperature==2,"same-owner reconnect clears offline ordinary PCC before expert submission");
        UnifiedColorAndroidHost.installTransport(e.owner,r);
        yes(r.owner!=sameSession&&e.neutralWrites==neutral+1&&r.stored.frame.adjustments,"stock changes while disarmed reload explicit-user snapshot and cannot reuse neutral request");
        UnifiedColorAndroidHost.binderRequest(26,46,4,10);e.drain();
        yes(e.neutralWrites==neutral+1,"reconnected expert parameters still avoid duplicate neutral commands");
        e=new Endpoint();e.scheme=1;r=bind(e);observer=UnifiedColorAndroidHost.captureObserver(e.owner);
        e.blocked=true;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(r.policyBlocked,"policy event pauses existing receiver immediately");
        e.scheme=4;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode");
        UnifiedColorAndroidHost.binderRequest(26,267,8,10);e.drain();
        yes(!r.stored.frame.adjustments,"HDR deferred expert entry leaves old ordinary desired untouched until reconcile");
        r.events.clear();UnifiedColorEngineTest.Receiver paused=r;
        r.during=()->yes(paused.policyBlocked,"latest saved replacement occurs while receiver remains paused");
        e.blocked=false;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(r.stored.frame.adjustments&&r.stored.frame.parameters()[8]==267,"HDR exit explicitly restores latest saved gamma from ordinary desired");
        yes(r.events.equals(java.util.Arrays.asList("pause","replace","resume")),"pause then replace then resume ordering");
        e.blocked=true;UnifiedColorAndroidHost.policyChanged(e.owner);
        UnifiedColorAndroidHost.binderRequest(26,255,8,10);UnifiedColorAndroidHost.binderRequest(26,0,11,10);e.drain();
        e.blocked=false;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(!r.stored.frame.adjustments,"withdraw cancels deferred restore and is not undone on policy release");
        e.blocked=true;UnifiedColorAndroidHost.policyChanged(e.owner);
        UnifiedColorAndroidHost.binderRequest(26,260,8,10);e.drain();
        e.scheme=2;e.temperature=3;UnifiedColorAndroidHost.settingsChanged(e.owner,observer,"screen_optimize_mode");e.drain();
        e.blocked=false;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(!r.stored.frame.adjustments&&e.requested==307&&e.lastTemperature==3,"ordinary scheme chosen during HDR wins over deferred expert values");
        e.accessibility=true;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(r.policyBlocked,"accessibility change pauses receiver without new UI input");
        e.accessibility=false;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(!r.policyBlocked,"accessibility release reconciles current ordinary state");
        e.policyKnown=false;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(r.policyBlocked,"lost source actively pauses existing layer");
        e=new Endpoint();e.policyKnown=false;r=bind(e);observer=UnifiedColorAndroidHost.captureObserver(e.owner);
        e.raw[8]=269;
        yes(!UnifiedColorAndroidHost.binderRequest(26,269,8,10),"unknown policy keeps stock expert requests flowing");
        e.policyKnown=true;UnifiedColorAndroidHost.policyChanged(e.owner);
        yes(r.stored.frame.parameters()[8]==269,"first arm reloads actual explicit-user saved values changed while unknown");
        Object hdrOwner=new Object(),display=new Object();ColorPolicyState.beginHdrSource(hdrOwner);
        RuntimeEndpoint live=new RuntimeEndpoint();r=new UnifiedColorEngineTest.Receiver();r.caps=0x307;live.receiver=r;
        UnifiedColorAndroidHost.bindEndpoint(live);UnifiedColorAndroidHost.setupComplete(live.owner);live.drain();
        yes(r.owner==null,"HAL Hello absence capability alone cannot Begin before actual HDR initial callback");
        ColorPolicyState.publishHdr(hdrOwner,display,0,0);live.drain();
        yes(r.owner!=null&&r.stored.frame.adjustments,"real HDR initial plus accessibility and HAL absence capability arms current user");
        ColorPolicyState.publishHdr(hdrOwner,display,1,0);live.drain();
        yes(r.policyBlocked,"subscribed real HDR callback suspends accepted receiver without UI event");
        UnifiedColorAndroidHost.binderRequest(26,264,8,10);live.drain();
        ColorPolicyState.publishHdr(hdrOwner,display,0,0);live.drain();
        yes(!r.policyBlocked&&r.stored.frame.parameters()[8]==264,"subscribed actual SDR callback restores latest deferred gamma");
        live=new RuntimeEndpoint();live.health=true;
        UnifiedColorAndroidHost.bindEndpoint(live);UnifiedColorAndroidHost.setupComplete(live.owner);live.drain();
        yes(live.delayed.size()==1,"late HAL startup schedules one health retry even with no new UI/policy event");
        r=new UnifiedColorEngineTest.Receiver();r.caps=0x307;live.receiver=r;
        live.delayed.remove().run();live.drain();
        yes(r.owner!=null&&live.delayed.size()==1,"health retry obtains late HAL Hello and arms from actual cached HDR state");
        int begins=r.begins,events=r.events.size();attempts=r.attempts;neutral=live.neutralWrites;
        Runnable healthy=live.delayed.remove();healthy.run();live.drain();
        yes(r.begins==begins&&r.events.size()==events&&r.attempts==attempts&&live.neutralWrites==neutral,
            "healthy periodic probe cannot acquire lease, change policy, rewrite desired or send temperature");
        yes(live.delayed.size()==1&&live.delayed.peek()==healthy,"one lifecycle reuses exactly one health task");
        live.legacy=false;ColorPolicyRuntime oldRuntime=live.runtime;
        live.delayed.remove().run();live.drain();
        yes(!oldRuntime.healthy()&&!live.runtime.known()&&r.policyBlocked,"changed route revokes old subscription and holds uncovered new route");
        oldRuntime.backend(0x307,true);
        yes(!live.runtime.known()&&r.policyBlocked,"old runtime cannot revive capability after route change");
        live.legacy=true;live.delayed.remove().run();live.drain();
        yes(live.runtime.known()&&!r.policyBlocked&&r.begins==begins,"return to legacy route reloads Hello capability and actual HDR replay without re-Begin");
        ColorPolicyState.beginHdrSource(new Object());live.drain();
        live.delayed.remove().run();live.drain();
        yes(!live.runtime.known()&&r.policyBlocked,"health tick never invents SDR for a new HDR source without a real first event");
        Runnable oldRetry=live.delayed.remove();UnifiedColorAndroidHost.userChanging(live.owner,11);live.user=11;
        oldRetry.run();yes(r.owner==null&&live.delayed.isEmpty(),"old lifecycle health task cannot reconnect new user");
        UnifiedColorAndroidHost.setupComplete(live.owner);live.drain();int connects=live.connects;
        oldRetry.run();yes(live.delayed.size()==1&&live.connects==connects,"old task cannot cancel or duplicate new-user health task");
        UnifiedColorAndroidHost.observerDetached(live.owner);
        yes(live.delayed.isEmpty(),"observer teardown cancels lifecycle health work");
        live=new RuntimeEndpoint();live.health=true;live.rejectDelayed=true;
        UnifiedColorAndroidHost.bindEndpoint(live);UnifiedColorAndroidHost.setupComplete(live.owner);
        yes(live.delayed.isEmpty()&&UnifiedColorAndroidHost.status()==UnifiedColorAndroidHost.Status.POST_FAILED,
            "rejected delayed Handler scheduling is reported and never treated as a live retry");
        live.rejectDelayed=false;UnifiedColorAndroidHost.setupComplete(live.owner);
        yes(live.delayed.size()==1,"repeated completed setup can recover rejected delayed scheduling without rebinding snapshot");
        System.out.println("PASS Android lifecycle seam checks="+checks);
    }
}
