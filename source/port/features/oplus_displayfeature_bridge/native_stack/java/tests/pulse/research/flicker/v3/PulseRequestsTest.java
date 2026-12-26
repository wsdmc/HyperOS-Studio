package research.flicker.v3;
import java.io.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
public final class PulseRequestsTest {
    private static int checks;
    private static void check(boolean value){++checks;if(!value)throw new AssertionError("check "+checks);}
    public static void main(String[] args)throws Exception{
        Process process=new ProcessBuilder(args[0],"--pipe").start();
        BufferedWriter output=new BufferedWriter(new OutputStreamWriter(process.getOutputStream()));
        BufferedReader input=new BufferedReader(new InputStreamReader(process.getInputStream()));
        int[] calls={0},recomputes={0};
        PulseRequests.Backend backend=new PulseRequests.Backend(){
            public void issue(int ui)throws Exception{output.write(Integer.toString(ui));output.newLine();output.flush();
                String[] reply=input.readLine().split(" ");check(Integer.parseInt(reply[0])==0);
                check(Integer.parseInt(reply[1])==(ui==1?0:ui==0?1:2));++calls[0];}
            public void recompute(){++recomputes[0];}
        };
        PulseRequests r=new PulseRequests();check(PulseRequests.REQUEST_MASK==7);
        for(String bad:new String[]{null,"", "3","true"," 1"})check(PulseRequests.parse(bad)==-1);
        r.update(0,1,false,true);check(r.drive(backend)==0&&calls[0]==0);
        for(int ui:new int[]{1,0,2}){r.update(0,ui,true,true);check(r.drive(backend)>0);
            check(r.phase()==PulseRequests.Phase.CALL_RETURNED_UNCONFIRMED);check(r.drive(backend)==0);}
        check(calls[0]==3&&recomputes[0]==3&&r.mayHaveChanged());
        r.update(1,-1,true,true);check(r.drive(backend)==0&&calls[0]==3);
        r.update(1,2,true,true);check(r.drive(backend)>0);
        r.update(1,2,false,false);check(r.drive(backend)==0);
        r.update(1,2,true,false);check(r.drive(backend)>0&&calls[0]==5);
        r.update(1,1,true,true);check(r.drive(new PulseRequests.Backend(){
            public void issue(int ui)throws Exception{throw new IOException("controlled");}public void recompute(){throw new AssertionError();}})==0);
        check(r.phase()==PulseRequests.Phase.FAILED_UNCONFIRMED);
        r.update(1,0,true,true);check(r.drive(backend)>0&&calls[0]==6);
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        r.update(1,2,true,true);Thread worker=new Thread(()->r.drive(new PulseRequests.Backend(){
            public void issue(int ui)throws Exception{entered.countDown();if(!release.await(2,TimeUnit.SECONDS))throw new IOException("timeout");}
            public void recompute(){throw new AssertionError("stale recompute");}}));worker.start();
        check(entered.await(2,TimeUnit.SECONDS));r.suspend();check(r.phase()==PulseRequests.Phase.SUSPENDED);
        release.countDown();worker.join();check(r.mayHaveChanged()&&r.phase()==PulseRequests.Phase.SUSPENDED);
        output.close();check(process.waitFor()==0);
        System.out.println("PASS "+checks+" Java lifecycle -> native Panel201 protocol checks");
    }
}
