package research.color;

import java.util.ArrayDeque;

public final class ColorPolicyRuntimeTest {
    static int checks;
    static void yes(boolean value,String why){checks++;if(!value)throw new AssertionError(why);}
    static final class Host implements ColorPolicyRuntime.Host {
        final ArrayDeque<Runnable> queue=new ArrayDeque<>();
        int user=10,changed,lost;boolean accessibility,fail,readFail;
        public boolean post(Runnable task){return !fail&&queue.offer(task);}
        public boolean current(int expected){return user==expected;}
        public boolean accessibility()throws Exception{if(readFail)throw new Exception("unavailable");return accessibility;}
        public void changed(){changed++;}
        public void lost(){lost++;}
        void drain(){while(!queue.isEmpty())queue.remove().run();}
    }
    public static void main(String[] args){
        Host host=new Host();Object source=new Object(),display=new Object();
        ColorPolicyState.beginHdrSource(source);
        ColorPolicyRuntime runtime=new ColorPolicyRuntime(10,host);runtime.start();host.drain();
        yes(!runtime.snapshot().known(ColorPolicyState.Source.HDR),"register is not initial SDR");
        yes(runtime.snapshot().known(ColorPolicyState.Source.ACCESSIBILITY),"CDS setup reads actual accessibility");
        yes(!runtime.known()&&runtime.blocked(),"unimplemented game/video effective sources remain unknown");
        ColorPolicyState.publishHdr(source,display,1,2);host.drain();
        yes(runtime.snapshot().known(ColorPolicyState.Source.HDR)&&
            (runtime.snapshot().reasons&ColorPolicyState.HDR_FRAME)!=0,"actual SF callback activates HDR");
        ColorPolicyState.publishHdr(source,display,0,0);host.drain();
        yes((runtime.snapshot().reasons&ColorPolicyState.HDR_FRAME)==0,"actual SF callback clears HDR");
        host.accessibility=true;runtime.accessibilityChanged();
        yes(runtime.snapshot().accessibilityHeld(),"accessibility callback held");
        host.readFail=true;runtime.accessibilityChanged();
        yes(!runtime.snapshot().known(ColorPolicyState.Source.ACCESSIBILITY),"read failure loses truth");
        host.readFail=false;host.accessibility=false;runtime.accessibilityChanged();
        yes(!runtime.snapshot().accessibilityHeld(),"actual read recovers source");
        runtime.videoV1Subscribed();
        yes(!runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"property callback registration is not an initial value");
        runtime.videoV1Changed("0","0",11);
        yes(runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"valid complete property snapshot accepted");
        runtime.videoV1Changed("8","0",11);
        yes((runtime.snapshot().reasons&ColorPolicyState.VIDEO_STYLE)!=0,"version2 extended style active");
        runtime.videoV1Changed("8","0",4);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"wrong version range invalidates source");
        runtime.videoV1Changed("","0",11);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"absent property is unknown");
        runtime.videoV1Changed("0","1",11);
        yes((runtime.snapshot().reasons&ColorPolicyState.VIDEO_STYLE)!=0,"cinema LUT independently blocks");
        runtime.requested(27);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"mode27 request invalidates and does not claim effective video");
        runtime.requested(19);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.GAME),"mode19 request is not effective game HDR");
        runtime.backend(7,true);
        yes(!runtime.known(),"legacy Hello without absence capability does not invent inactive backends");
        runtime.backend(0x307,true);
        yes(runtime.known()&&!runtime.blocked(),"authenticated current HAL declares no implementations for GAME19 and VIDEO27");
        runtime.requested(19);runtime.requested(27);
        yes(runtime.known()&&!runtime.blocked(),"requests cannot activate a backend absent for receiver lifetime");
        runtime.backend(7,true);
        yes(!runtime.known(),"reconnecting to old HAL removes previously confirmed absence");
        runtime.backend(0x307,false);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.VIDEO),"HAL absence does not cover SF or mixed Video routes");
        Object newer=new Object();ColorPolicyState.beginHdrSource(newer);host.drain();
        yes(!runtime.snapshot().known(ColorPolicyState.Source.HDR),"new source removes old initial state");
        ColorPolicyState.publishHdr(source,display,0,0);host.drain();
        yes(!runtime.snapshot().known(ColorPolicyState.Source.HDR),"old publisher cannot restore known");
        ColorPolicyState.publishHdr(newer,display,1,0);runtime.close();host.drain();
        yes(runtime.snapshot().user==-1&&!runtime.known(),"closed subscription rejects queued old event");
        runtime=new ColorPolicyRuntime(10,host);runtime.start();host.drain();
        yes(runtime.snapshot().known(ColorPolicyState.Source.HDR),"new subscription replays genuine current event");
        host.fail=true;ColorPolicyState.publishHdr(newer,display,0,0);
        yes(!runtime.snapshot().known(ColorPolicyState.Source.HDR),"post failure invalidates source");
        yes(host.lost==1&&runtime.snapshot().user==-1,"producer post failure immediately revokes owner without Handler work");
        runtime.close();System.out.println("PASS live policy subscription checks="+checks);
    }
}
