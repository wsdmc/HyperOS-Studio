package research.color;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;

/** Production Java codec -> real native HAL Relay -> real STC Server/Receiver.
 * A separate native Client changes accepted toolbox state on the same Server. */
public final class ToolboxNativeTest {
    private static int checks,sequence;
    private static Path commands;
    private static void yes(boolean condition,String reason){checks++;if(!condition)throw new AssertionError(reason);}
    private static void command(String command)throws Exception{Files.writeString(commands,(++sequence)+" "+command+"\n");}
    private static void state(ColorWireTransport transport,int flags,String reason)throws Exception{
        yes(transport.probe(),reason+" Hello");yes(transport.toolboxState()==flags,reason+" flags");
    }
    public static void main(String[] args)throws Exception {
        commands=Path.of(args[1]);Files.writeString(commands,"");
        Process process=ColorWireNativeTest.process(args[0],args[2]);
        ColorWireTransport transport=new ColorWireTransport(process.getInputStream(),process.getOutputStream(),()->{});
        yes((transport.capabilities()&0x400)!=0&&transport.toolboxState()==-1,"authenticated cap is not yet user/session source truth");
        UnifiedColorEngine engine=new UnifiedColorEngine();
        UnifiedColorEngine.Session session=engine.bind(10,UnifiedColorEngineTest.INITIAL,UnifiedColorEngineTest.DEFAULTS);
        engine.expert(session,10,0,false);yes(engine.connect(transport)==UnifiedColorEngine.Delivery.IDLE,"real native Begin");
        state(transport,0x20,"first user idle");yes(transport.policy(true,false,true,false),"initial hard policy");
        yes(engine.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"expert complete frame reaches native");
        command("hal 19 1");state(transport,0x60,"HAL game selection");
        yes(transport.policy(true,true,true,false),"occupied expert hold uses independent hard permit");
        command("inspect 1 0");state(transport,0x60,"STC hard policy remains allowed while occupied");
        command("hal 27 4");state(transport,0xe0,"HAL game plus video selection");
        yes(transport.policy(true,true,true,true),"hard HDR/accessibility block");
        command("inspect 1 1");state(transport,0xe0,"hard block preserves accepted occupancy");
        yes(transport.policy(true,true,true,false),"hard blocker exit");
        command("hal 27 0");state(transport,0x60,"video off preserves game");
        command("hal 19 0");state(transport,0x20,"toolbox exit");
        yes(transport.policy(true,false,true,false),"expert resumes");engine.expert(session,4,40,false);
        yes(engine.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"latest expert frame accepted after exit");
        command("hal 19 4");state(transport,0x60,"supported game4 factory SDR filter");
        command("hal 27 3");state(transport,0xe0,"supported video3 LUT");
        command("unsupported 27 11");state(transport,0x60,"unsupported HAL video clears only video source");
        // This Client bypasses the Relay's selection cache. Its newer ticket
        // changes CPU state; the next HAL Hello must expose that fresh state.
        command("direct 0 4");state(transport,0xa0,"independent STC client replaces relay cache");
        command("direct 2 0");state(transport,0x60,"independent current selection update");
        command("drop_direct 0 0");state(transport,0x20,"independent owner EOF observed through fresh Hello");
        command("hal 19 1");state(transport,0x60,"HAL reacquires retired toolbox lease");
        command("reconnect 0 0");
        ColorWireTransport next=new ColorWireTransport(process.getInputStream(),process.getOutputStream(),()->{});
        yes(next.toolboxState()==-1,"new upstream channel source unknown before Begin");
        yes(engine.connect(next)==UnifiedColorEngine.Delivery.IDLE,"same user reconnect Begin");transport=next;
        state(transport,0x60,"same user reconnect keeps accepted toolbox selection");
        command("inspect 0 1");state(transport,0x60,"reconnect suspends hard protection until current Policy");
        yes(transport.policy(true,true,true,false),"hard policy reestablished");
        command("reconnect 0 0");next=new ColorWireTransport(process.getInputStream(),process.getOutputStream(),()->{});
        session=engine.bind(11,UnifiedColorEngineTest.INITIAL,UnifiedColorEngineTest.DEFAULTS);engine.expert(session,10,0,false);
        yes(engine.connect(next)==UnifiedColorEngine.Delivery.IDLE,"new numeric user Begin");transport=next;
        state(transport,0x20,"new user fences old selection");
        command("hal 27 4");state(transport,0xa0,"new user explicit command reacquires fresh toolbox ticket");
        command("reject_upstream 6 0");state(transport,0xa0,"system_server ToolboxReplace rejected");
        command("reject_upstream 7 0");state(transport,0xa0,"system_server ToolboxInspect rejected");
        transport.close();process.getOutputStream().close();
        yes(process.waitFor(5,TimeUnit.SECONDS)&&process.exitValue()==0,"EOF closes real expert and toolbox sockets");
        System.out.println("PASS real Java/HAL/STC toolbox wire checks="+checks);
    }
}
