package android.net;
import java.io.*;import java.nio.*;import java.util.*;
/** Mirrors actual framework fd lifecycle; intentionally no eager create in timeout. */
public final class LocalSocket {
 public static final List<String> calls=new ArrayList<>();public static String failure="";
 private boolean created,closed;
 public LocalSocket(){calls.add("new");}
 public void connect(LocalSocketAddress address)throws IOException {
  calls.add("connect");created=true;
  if(!"op13.color.host.v2".equals(address.name))throw new AssertionError("wrong abstract socket");
  if(failure.equals("connect"))throw new IOException("refused");
 }
 public void setSoTimeout(int timeout)throws IOException {
  calls.add("timeout");if(!created)throw new IOException("socket not created");
  if(timeout!=500)throw new AssertionError("timeout changed");
  if(failure.equals("timeout"))throw new IOException("timeout failed");
 }
 public InputStream getInputStream()throws IOException {
  calls.add("input");if(!created||closed)throw new IOException("invalid fd");
  if(failure.equals("hello"))return new ByteArrayInputStream(new byte[0]);
  ByteBuffer b=ByteBuffer.allocate(96).order(ByteOrder.LITTLE_ENDIAN);
  b.putInt(0,0x32434644).putInt(4,2).putInt(8,96).putLong(16,42).putLong(24,1).putInt(72,0x307).putInt(76,1).putInt(88,-1);
  return new ByteArrayInputStream(b.array());
 }
 public OutputStream getOutputStream(){calls.add("output");return new ByteArrayOutputStream();}
 public void close(){calls.add("close");closed=true;}
}
