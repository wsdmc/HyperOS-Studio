package dev.rompolicy.merge;
import java.nio.file.*;
import java.nio.channels.*;
import org.json.*;
public final class HostWorker {
 public static void main(String[] args) throws Exception {
  if(args.length!=3)throw new IllegalArgumentException("HostWorker JOB TOOL_DIR merge|restore");
  Path job=Paths.get(args[0]),tools=Paths.get(args[1]);
  Engine.canonical(job);Engine.canonical(tools);
  try(FileChannel channel=FileChannel.open(Paths.get("/root/oneplus13-hyperos4-work/maga-upstream-host.lock"),StandardOpenOption.CREATE,StandardOpenOption.WRITE);FileLock lock=channel.tryLock()) {
   if(lock==null)throw new IllegalStateException("Another original Maga merge is running");
   if(args[2].equals("restore"))Engine.restore(job,tools);
   else if(args[2].equals("merge"))new Engine(job,tools,new JSONObject(Engine.text(job.resolve("request.json")))).execute();
   else throw new IllegalArgumentException("Unknown mode");
  }
 }
}
