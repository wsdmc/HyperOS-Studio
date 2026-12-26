package research.color;

import java.util.ArrayDeque;
import java.util.ArrayList;

public final class ColorPolicyStateTest {
    private static int checks;
    private static void check(boolean value){++checks;if(!value)throw new AssertionError("check "+checks);}
    private static final class Queue implements ColorPolicyState.Poster {
        final ArrayDeque<Runnable> tasks=new ArrayDeque<>();boolean accepted=true;
        public boolean post(Runnable task){if(!accepted)return false;tasks.add(task);return true;}
        void drain(){while(!tasks.isEmpty())tasks.remove().run();}
    }
    public static void main(String[] args){
        ColorPolicyState state=new ColorPolicyState();state.bind(0,true);
        ColorPolicyState.Token hdr=state.subscribe(ColorPolicyState.Source.HDR);
        ColorPolicyState.Token game=state.subscribe(ColorPolicyState.Source.GAME);
        ColorPolicyState.Token video=state.subscribe(ColorPolicyState.Source.VIDEO);
        ColorPolicyState.Token access=state.subscribe(ColorPolicyState.Source.ACCESSIBILITY);
        check(!state.snapshot().allKnown());check(state.snapshot().javaHalDeferred());
        check(state.update(game,1,0));check(state.update(video,1,0));check(state.update(access,1,0));
        // Confirmed native per-frame protection can run while Java HDR is unknown.
        check(state.snapshot().nativePolicyKnown());check(!state.snapshot().nativeLayerHeld());
        check(!state.snapshot().javaHalPolicyKnown());check(state.snapshot().javaHalDeferred());
        check(state.update(hdr,1,ColorPolicyState.HDR_FRAME));
        check(state.snapshot().allKnown());check(state.snapshot().javaHalDeferred());
        check(!state.snapshot().nativeLayerHeld());
        check(!state.update(hdr,1,0));check(!state.update(hdr,0,0));
        check(state.update(hdr,2,0));check(!state.snapshot().javaHalDeferred());
        check(state.update(game,2,ColorPolicyState.FORCE_DISABLE_EYECARE));
        check(!state.snapshot().javaHalDeferred());check(!state.snapshot().nativeLayerHeld());
        check(state.update(access,2,ColorPolicyState.ACCESSIBILITY));
        check(state.snapshot().nativeLayerHeld());check(!state.snapshot().javaHalDeferred());
        check(state.update(game,3,ColorPolicyState.GAME_HDR));check(state.snapshot().javaHalDeferred());
        check(state.lost(video));check(!state.snapshot().nativePolicyKnown());
        check(!state.update(video,2,0));
        ColorPolicyState.Token replacement=state.subscribe(ColorPolicyState.Source.VIDEO);
        check(state.update(replacement,1,0));
        state.bind(10,true);check(!state.update(game,100,0));check(!state.snapshot().allKnown());
        ColorPolicyState.Token newHdr=state.subscribe(ColorPolicyState.Source.HDR);
        check(!state.update(newHdr,1,ColorPolicyState.VIDEO_STYLE));
        check(state.update(newHdr,1,0));state.invalidate();check(!state.update(newHdr,2,0));

        Queue queue=new Queue();ArrayList<ColorPolicyState.HdrEvent> events=new ArrayList<>();
        ColorPolicyState.HdrSubscription sub=ColorPolicyState.subscribeHdr(queue,events::add);
        queue.drain();check(events.isEmpty()); // No synthetic initial SDR event.
        Object owner=new Object(),display=new Object();
        ColorPolicyState.beginHdrSource(owner);queue.drain();
        check(events.size()==1&&!events.get(0).known());
        ColorPolicyState.publishHdr(owner,display,1,3);
        ColorPolicyState.publishHdr(owner,display,0,0);queue.drain();
        check(events.size()==3);check(events.get(1).known()&&events.get(1).hdr());
        check(events.get(2).known()&&!events.get(2).hdr());
        check(events.get(2).sequence>events.get(1).sequence);
        Object nextOwner=new Object();ColorPolicyState.beginHdrSource(nextOwner);
        ColorPolicyState.publishHdr(owner,display,4,0);queue.drain();
        check(events.size()==4&&!events.get(3).known());
        ColorPolicyState.publishHdr(nextOwner,display,2,0);queue.drain();
        check(events.size()==5&&events.get(4).hdr());
        check(events.get(4).generation>events.get(2).generation);
        Queue replayQueue=new Queue();ArrayList<ColorPolicyState.HdrEvent> replay=new ArrayList<>();
        ColorPolicyState.HdrSubscription replaySub=ColorPolicyState.subscribeHdr(replayQueue,replay::add);
        replayQueue.drain();check(replay.size()==1&&replay.get(0)==events.get(4));
        ColorPolicyState.publishHdr(nextOwner,display,0,0);replaySub.close();replayQueue.drain();
        check(replay.size()==1); // Old user/session cancelled before queued replay.
        queue.drain();check(!events.get(events.size()-1).hdr());
        queue.accepted=false;ColorPolicyState.publishHdr(nextOwner,display,1,0);
        check(!sub.healthy());sub.close();
        System.out.println("ColorPolicyState tests: "+checks+" checks passed; no Android integration installed");
    }
}
