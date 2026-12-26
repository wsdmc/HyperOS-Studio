import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.zip.*;
import com.android.tools.smali.dexlib2.dexbacked.*;
import com.android.tools.smali.baksmali.*;
import com.android.tools.smali.baksmali.Adaptors.ClassDefinition;
import com.android.tools.smali.baksmali.formatter.BaksmaliWriter;
public final class VerifyColorStateDex {
 static Map<String,DexBackedClassDef> classes(byte[] raw)throws IOException {
  DexBackedDexFile dex=new DexBackedDexFile(raw,0);
  Map<String,DexBackedClassDef> out=new TreeMap<>();
  for(int i=0;i<dex.classCount;i++) {
   DexBackedClassDef c=(DexBackedClassDef)dex.classSection.get(i);
   if(out.put(c.getType(),c)!=null)throw new IOException("duplicate "+c.getType());
  }
  return out;
 }
 static String normalize(String s){
  s=s.replaceAll("(?m)^    const-string/jumbo ","    const-string ").replaceAll("(?m)^    goto/(?:16|32) ", "    goto ");
  s=s.replaceAll("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:Z) = false$", "$1");
  s=s.replaceAll("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:[BSCI]) = 0x0$", "$1");
  s=s.replaceAll("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:J) = 0x0L$", "$1");
  s=s.replaceAll("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:(?:L[^;]+;|\\[[^ ]+)) = null$", "$1");
  s=s.replaceAll("(?m)^    nop\\r?\\n\\s*(:[a-z_]+_[0-9]+\\r?\\n    \\.(?:packed-switch|sparse-switch|array-data))", "    $1");
  java.util.regex.Matcher m=java.util.regex.Pattern.compile("(?ms)^\\.method[^\\n]*\\n.*?^\\.end method").matcher(s);
  List<String> methods=new ArrayList<>();while(m.find())methods.add(m.group().strip());Collections.sort(methods);
  String prefix=s.split("(?m)^# direct methods|^# virtual methods|^\\.method",2)[0].strip();
  return prefix+"\n"+String.join("\n",methods);
 }
 static String dump(DexBackedClassDef c)throws IOException {
  BaksmaliOptions o=new BaksmaliOptions();o.localsDirective=true;o.sequentialLabels=true;o.debugInfo=true;
  StringWriter s=new StringWriter();new ClassDefinition(o,c).writeTo(new BaksmaliWriter(s));return normalize(s.toString());
 }
 public static void main(String[] a)throws Exception {
  byte[] input;try(ZipFile z=new ZipFile(a[0])){try(InputStream in=z.getInputStream(z.getEntry("classes.dex"))){input=in.readAllBytes();}}
  Map<String,DexBackedClassDef> original=classes(input),candidate=classes(Files.readAllBytes(Path.of(a[1])));
  String target=a[2],patch=dump(classes(Files.readAllBytes(Path.of(a[3]))).get(target));
  if(!candidate.keySet().containsAll(original.keySet()))throw new IOException("original classes missing");
  int preserved=0;
  for(String key:original.keySet()) {
   String result=dump(candidate.get(key));
   if(key.equals(target)) {if(!result.equals(patch)){Path folder=Path.of(a[1]).getParent();Files.writeString(folder.resolve("mismatch-before.smali"),patch);Files.writeString(folder.resolve("mismatch-after.smali"),result);throw new IOException("target differs from reviewed patch: "+key);}}
   else {if(!result.equals(dump(original.get(key)))){Path folder=Path.of(a[1]).getParent();Files.writeString(folder.resolve("mismatch-before.smali"),dump(original.get(key)));Files.writeString(folder.resolve("mismatch-after.smali"),result);throw new IOException("unexpected class change: "+key);}preserved++;}
  }
  Set<String> added=new TreeSet<>(candidate.keySet());added.removeAll(original.keySet());
  Map<String,DexBackedClassDef> helpers=classes(Files.readAllBytes(Path.of(a[4])));
  helpers.keySet().removeIf(key->!key.startsWith("Lresearch/color/"));
  Set<String> expected=a[5].equals("true")?helpers.keySet():Collections.emptySet();
  if(!added.equals(expected))throw new IOException("wrong helper class set: "+added);
  for(String key:added) {
   if(!key.startsWith("Lresearch/color/OrdinaryColorHost")||key.contains("Test")||key.contains("Fake"))throw new IOException("unexpected helper "+key);
   if(!dump(candidate.get(key)).equals(dump(helpers.get(key))))throw new IOException("helper differs "+key);
  }
  System.out.println("{\"preserved_classes\":"+preserved+",\"patched_classes\":1,\"helper_classes\":"+added.size()+",\"all_class_bodies_checked\":true,\"jumbo_encoding_normalized\":true,\"art_verified\":false}");
 }
}
