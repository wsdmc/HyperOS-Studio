package research.color;
import android.net.LocalSocket;import android.util.Slog;import java.util.*;
public final class ExpertSocketLifecycleTest {
 static void yes(boolean ok,String reason){if(!ok)throw new AssertionError(reason);}
 public static void main(String[] args)throws Exception {
  boolean old=args.length>0;
  try(ColorWireTransport transport=ColorWireTransport.connectAndroid()){
   yes(!old,"old order unexpectedly connected");yes(transport.epoch()==42&&transport.capabilities()==0x307,"real hello codec");
   yes(LocalSocket.calls.equals(Arrays.asList("new","connect","timeout","input","output")),"fd lifecycle order "+LocalSocket.calls);
  }catch(Exception error){
   if(!old)throw error;
   Throwable cause=error;while(cause.getCause()!=null)cause=cause.getCause();
   yes("socket not created".equals(cause.getMessage()),"old failure not reproduced");
   yes(!LocalSocket.calls.contains("connect")&&LocalSocket.calls.contains("close"),"old must fail before connect");
   System.out.println("PASS old order reproduces socket not created before connect");return;
  }
  for(String phase:new String[]{"connect","timeout","hello"}){
   LocalSocket.calls.clear();LocalSocket.failure=phase;int before=Slog.lines.size();
   try{ColorWireTransport.connectAndroid();throw new AssertionError("failure accepted");}catch(java.io.IOException|ReflectiveOperationException expected){}
   yes(LocalSocket.calls.contains("close"),"failure leaks fd");
   yes(Slog.lines.subList(before,Slog.lines.size()).stream().anyMatch(line->line.contains("phase="+phase+" failure=IOException")),"missing phase-only failure");
   int after=Slog.lines.size();
   try{ColorWireTransport.connectAndroid();throw new AssertionError("failure accepted");}catch(java.io.IOException|ReflectiveOperationException expected){}
   yes(Slog.lines.size()==after,"repeated failure log must be rate limited");
  }
  yes(Slog.lines.stream().noneMatch(s->s.contains("socket not created")||s.contains("user=")||s.contains("expert_data")),"diagnostics contain arbitrary message/data");
  System.out.println("PASS connect -> timeout -> hello; close on each failure; phase-only rate-limited diagnostics");
 }
}
