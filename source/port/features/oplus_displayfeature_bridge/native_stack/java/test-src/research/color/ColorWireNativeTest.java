package research.color;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.CountDownLatch;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
public final class ColorWireNativeTest {
    static int checks;
    static void yes(boolean value,String reason){checks++;if(!value)throw new AssertionError(reason);}
    static Process process(String path,String... options)throws IOException {
        java.util.ArrayList<String> command=new java.util.ArrayList<>();
        if(System.getProperty("os.name").startsWith("Windows"))command.addAll(java.util.List.of("wsl.exe","-d","Debian","--exec",path));
        else command.add(Path.of(path).toString());command.addAll(java.util.List.of(options));return new ProcessBuilder(command).start();
    }
    static void closeDuringBegin()throws Exception {
        byte[] hello=new byte[ColorWireTransport.REPLY_SIZE];ByteBuffer b=ByteBuffer.wrap(hello).order(ByteOrder.LITTLE_ENDIAN);
        b.putInt(0,ColorWireTransport.MAGIC).putInt(4,2).putInt(8,hello.length).putLong(16,19).putLong(24,1).putInt(72,7);
        CountDownLatch reading=new CountDownLatch(1),closed=new CountDownLatch(1);int[] closes={0};
        InputStream input=new InputStream(){
            final ByteArrayInputStream initial=new ByteArrayInputStream(hello);
            public int read()throws IOException {byte[] bytes=new byte[1];return read(bytes,0,1)<0?-1:bytes[0]&255;}
            public int read(byte[] bytes,int offset,int length)throws IOException {
                if(initial.available()>0)return initial.read(bytes,offset,Math.min(length,3));
                reading.countDown();try{if(!closed.await(3,TimeUnit.SECONDS))throw new IOException("close did not interrupt read");}
                catch(InterruptedException error){Thread.currentThread().interrupt();throw new IOException(error);}return -1;
            }
        };
        ColorWireTransport transport=new ColorWireTransport(input,new ByteArrayOutputStream(),()->{closes[0]++;closed.countDown();});
        UnifiedColorEngine e=new UnifiedColorEngine();e.bind(10,UnifiedColorEngineTest.INITIAL,UnifiedColorEngineTest.DEFAULTS);
        UnifiedColorEngine.Delivery[] result={null};Thread worker=new Thread(()->result[0]=e.connect(transport));worker.start();
        yes(reading.await(2,TimeUnit.SECONDS),"real codec Begin blocked in read");e.invalidate();worker.join(3000);transport.close();
        yes(!worker.isAlive()&&result[0]==UnifiedColorEngine.Delivery.RETRY&&transport.epoch()==0&&closes[0]==1,"close interrupts Begin and is idempotent");
    }
    static void policyRefreshRetry(String path)throws Exception {
        Process process=process(path,"--fail-policy-refresh");
        ColorWireTransport transport=new ColorWireTransport(process.getInputStream(),process.getOutputStream(),()->process.getOutputStream().close());
        UnifiedColorEngine e=new UnifiedColorEngine();UnifiedColorEngine.Session session=e.bind(10,UnifiedColorEngineTest.INITIAL,UnifiedColorEngineTest.DEFAULTS);e.expert(session,10,0,false);
        yes(e.connect(transport)==UnifiedColorEngine.Delivery.IDLE,"retry harness begin");
        yes(!transport.policy(true,false),"refresh failure after accepted policy");
        yes(transport.policy(true,true),"changed policy advances accepted failed revision");
        yes(e.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"replacement follows synchronized policy revision");
        transport.close();yes(process.waitFor(3,TimeUnit.SECONDS)&&process.exitValue()==0,"failed-policy test revokes at EOF");
    }
    public static void main(String[] args)throws Exception {
        String path=args[0];Process process=process(path);
        ColorWireTransport transport=new ColorWireTransport(process.getInputStream(),process.getOutputStream(),()->process.getOutputStream().close());
        if(args.length>1)yes((transport.capabilities()&0x300)==0x300,"actual current HAL Hello proves absent GAME19/VIDEO27 before Begin");
        yes(transport.probe(),"read-only Hello health probe before Begin");
        UnifiedColorEngine engine=new UnifiedColorEngine();UnifiedColorEngine.Session session=engine.bind(10,UnifiedColorEngineTest.INITIAL,UnifiedColorEngineTest.DEFAULTS);
        engine.expert(session,10,0,false);
        yes(engine.connect(transport)==UnifiedColorEngine.Delivery.IDLE,"native begin");
        yes(transport.probe(),"session health Hello keeps current lease");
        yes(transport.policy(true,false),"actual native policy accepted");
        yes(engine.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"Java complete frame accepted by C++");
        engine.expert(session,8,260,true);engine.expert(session,4,30,false);
        yes(engine.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"partial merged state crosses wire");
        yes(transport.policy(true,true),"native suspension");
        engine.expert(session,11,0,false);yes(engine.flush()==UnifiedColorEngine.Delivery.ACCEPTED,"withdraw while blocked");
        engine.invalidate();yes(transport.epoch()==0,"lifecycle closes persistent channel");
        yes(process.waitFor(3,TimeUnit.SECONDS)&&process.exitValue()==0,"native receiver inactive at EOF");
        closeDuringBegin();policyRefreshRetry(path);
        System.out.println("PASS Java/native wire checks="+checks);
    }
}
