import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.*;
import java.util.zip.*;
import brut.androlib.smali.SmaliBuilder;
import com.android.tools.smali.baksmali.BaksmaliOptions;
import com.android.tools.smali.baksmali.Adaptors.ClassDefinition;
import com.android.tools.smali.baksmali.formatter.BaksmaliWriter;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedClassDef;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile;
import com.android.tools.smali.dexlib2.writer.builder.DexBuilder;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;

/** Compare all current ROM class bodies and every planned target/helper class. */
public final class VerifyDisplayDex {
    private static final Pattern P_DEX_NAME = Pattern.compile("classes[0-9]*\\.dex");
    private static final Pattern P_JUMBO = Pattern.compile("(?m)^    const-string/jumbo ");
    private static final Pattern P_GOTO = Pattern.compile("(?m)^    goto/(?:16|32) ");
    private static final Pattern P_FIELD_Z = Pattern.compile("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:Z) = false$");
    private static final Pattern P_FIELD_NUM = Pattern.compile("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:[BSCI]) = 0x0$");
    private static final Pattern P_FIELD_J = Pattern.compile("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:J) = 0x0L$");
    private static final Pattern P_FIELD_REF = Pattern.compile("(?m)^(\\.field (?:[^\\n]* )?static [^\\n]*:(?:L[^;]+;|\\[[^ ]+)) = null$");
    private static final Pattern P_NOP_SWITCH = Pattern.compile("(?m)^    nop\\r?\\n\\s*(:[a-z_]+_[0-9]+\\r?\\n    \\.(?:packed-switch|sparse-switch|array-data))");
    private static final Pattern P_METHOD = Pattern.compile("(?ms)^\\.method[^\\n]*\\n.*?^\\.end method");
    private static final Pattern P_PREFIX_SPLIT = Pattern.compile("(?m)^# direct methods|^# virtual methods|^\\.method");

    static String normalize(String s) {
        if (s.indexOf("const-string/jumbo ") >= 0) s = P_JUMBO.matcher(s).replaceAll("    const-string ");
        if (s.indexOf("goto/") >= 0) s = P_GOTO.matcher(s).replaceAll("    goto ");
        if (s.indexOf(" = false") >= 0) s = P_FIELD_Z.matcher(s).replaceAll("$1");
        if (s.indexOf(" = 0x0") >= 0) {
            s = P_FIELD_NUM.matcher(s).replaceAll("$1");
            if (s.indexOf(" = 0x0L") >= 0) s = P_FIELD_J.matcher(s).replaceAll("$1");
        }
        if (s.indexOf(" = null") >= 0) s = P_FIELD_REF.matcher(s).replaceAll("$1");
        if (s.indexOf("    nop") >= 0) s = P_NOP_SWITCH.matcher(s).replaceAll("    $1");
        Matcher m = P_METHOD.matcher(s);
        List<String> methods = new ArrayList<>();
        while (m.find()) methods.add(m.group().strip());
        Collections.sort(methods);
        String prefix = P_PREFIX_SPLIT.split(s, 2)[0].strip();
        return prefix + "\n" + String.join("\n", methods);
    }

    static String dump(DexBackedClassDef c) throws IOException {
        BaksmaliOptions o = new BaksmaliOptions();
        o.localsDirective = true;
        o.sequentialLabels = true;
        o.debugInfo = true;
        StringWriter s = new StringWriter(4096);
        new ClassDefinition(o, c).writeTo(new BaksmaliWriter(s));
        return normalize(s.toString());
    }

    static Map<String, byte[]> readDexEntries(Path archive) throws IOException {
        Map<String, byte[]> entries = new TreeMap<>();
        try (ZipFile zip = new ZipFile(archive.toFile())) {
            for (ZipEntry entry : Collections.list(zip.entries())) {
                if (P_DEX_NAME.matcher(entry.getName()).matches()) {
                    try (InputStream in = zip.getInputStream(entry)) {
                        entries.put(entry.getName(), in.readAllBytes());
                    }
                }
            }
        }
        return entries;
    }

    static Map<String, DexBackedClassDef> read(Path archive) throws IOException {
        Map<String, DexBackedClassDef> classes = new TreeMap<>();
        for (byte[] raw : readDexEntries(archive).values()) {
            DexBackedDexFile dex = new DexBackedDexFile(raw, 0);
            for (int i = 0; i < dex.classCount; i++) {
                DexBackedClassDef c = (DexBackedClassDef) dex.classSection.get(i);
                if (classes.put(c.getType(), c) != null) throw new IOException("Duplicate class " + c.getType());
            }
        }
        return classes;
    }

    static Map<String, String> methods(String text) {
        Map<String, String> out = new TreeMap<>();
        Matcher matches = P_METHOD.matcher(text);
        while (matches.find()) {
            String method = matches.group();
            int nl = method.indexOf('\n');
            String header = nl >= 0 ? method.substring(0, nl) : method;
            out.put(header.substring(header.lastIndexOf(' ') + 1), method);
        }
        return out;
    }

    static final Set<String> ALLOWED_PREFIXES = Set.of("Lresearch/color/", "Lresearch/cwb/", "Lresearch/fusion/", "Lresearch/flicker/v3/", "Lresearch/flicker/settings/");
    static boolean owned(String name, Set<String> prefixes) { return prefixes.stream().anyMatch(name::startsWith); }
    static Set<String> ownedNames(Set<String> names, Set<String> prefixes) {
        Set<String> result = new TreeSet<>();
        for (String name : names) if (owned(name, prefixes)) result.add(name);
        return result;
    }

    static Map<String, Set<String>> manifest(Path path) throws IOException {
        Set<String> prefixes = new TreeSet<>(), classes = new TreeSet<>();
        for (String row : Files.readAllLines(path)) {
            String[] parts = row.split("\t", -1);
            if (parts.length != 2) throw new IOException("Invalid helper manifest row");
            if (parts[0].equals("prefix")) {
                if (!ALLOWED_PREFIXES.contains(parts[1]) || !prefixes.add(parts[1])) throw new IOException("Invalid helper namespace");
            } else if (parts[0].equals("class")) {
                if (!parts[1].matches("L[^;]+;") || !classes.add(parts[1])) throw new IOException("Invalid helper class entry");
            } else throw new IOException("Unknown helper manifest field");
        }
        if (classes.stream().anyMatch(name -> !owned(name, prefixes))) throw new IOException("Helper outside active source namespace");
        return Map.of("prefixes", prefixes, "classes", classes);
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 5) throw new IOException("Explicit helper manifest required");
        Map<String, Set<String>> manifest = manifest(Path.of(args[4]));
        Set<String> prefixes = manifest.get("prefixes"), helpers = manifest.get("classes");

        Map<String, byte[]> beforeRaw = readDexEntries(Path.of(args[0]));
        Map<String, byte[]> afterRaw = readDexEntries(Path.of(args[1]));
        Map<String, DexBackedClassDef> before = new HashMap<>();
        Map<String, DexBackedClassDef> after = new HashMap<>();
        Set<String> identicalClasses = new HashSet<>();

        Set<String> allDexNames = new TreeSet<>();
        allDexNames.addAll(beforeRaw.keySet());
        allDexNames.addAll(afterRaw.keySet());
        for (String dexName : allDexNames) {
            byte[] b = beforeRaw.get(dexName);
            byte[] a = afterRaw.get(dexName);
            if (b != null && a != null && Arrays.equals(b, a)) {
                // Byte-identical DEX: skip baksmali/normalize for non-planned classes,
                // while still indexing class descriptors for duplicate/manifest/presence checks.
                DexBackedDexFile dex = new DexBackedDexFile(a, 0);
                for (int i = 0; i < dex.classCount; i++) {
                    DexBackedClassDef c = (DexBackedClassDef) dex.classSection.get(i);
                    String type = c.getType();
                    if (before.put(type, c) != null) throw new IOException("Duplicate class " + type);
                    if (after.put(type, c) != null) throw new IOException("Duplicate class " + type);
                    identicalClasses.add(type);
                }
            } else {
                if (b != null) {
                    DexBackedDexFile dex = new DexBackedDexFile(b, 0);
                    for (int i = 0; i < dex.classCount; i++) {
                        DexBackedClassDef c = (DexBackedClassDef) dex.classSection.get(i);
                        if (before.put(c.getType(), c) != null) throw new IOException("Duplicate class " + c.getType());
                    }
                }
                if (a != null) {
                    DexBackedDexFile dex = new DexBackedDexFile(a, 0);
                    for (int i = 0; i < dex.classCount; i++) {
                        DexBackedClassDef c = (DexBackedClassDef) dex.classSection.get(i);
                        if (after.put(c.getType(), c) != null) throw new IOException("Duplicate class " + c.getType());
                    }
                }
            }
        }

        Map<String, DexBackedClassDef> expected = new HashMap<>();
        DexBuilder dex = new DexBuilder(new Opcodes(29));
        SmaliBuilder assembler = new SmaliBuilder(35);
        for (String path : Files.readAllLines(Path.of(args[2]))) if (!path.isBlank())
            if (!assembler.buildFile(new File(path), dex)) throw new IOException("Cannot assemble planned class " + path);
        Path review = Path.of(args[3]);
        FileDataStore store = new FileDataStore(review.toFile());
        try { dex.writeTo(store); } finally { store.raf.close(); }
        expected.putAll(VerifyColorStateDex.classes(Files.readAllBytes(review)));

        if (!ownedNames(after.keySet(), prefixes).equals(helpers) || !ownedNames(expected.keySet(), prefixes).equals(helpers))
            throw new IOException("Helper class set differs from current source manifest");
        for (String name : before.keySet()) if (!owned(name, prefixes) && !after.containsKey(name)) throw new IOException("Original ROM class removed " + name);
        for (String name : after.keySet()) if (!before.containsKey(name) && !expected.containsKey(name)) throw new IOException("Unplanned new class " + name);

        AtomicInteger untouched = new AtomicInteger();
        AtomicInteger planned = new AtomicInteger();
        AtomicInteger retained = new AtomicInteger();
        try {
            after.entrySet().parallelStream().forEach(item -> {
                String name = item.getKey();
                DexBackedClassDef desired = expected.get(name);
                if (desired == null && identicalClasses.contains(name)) {
                    untouched.incrementAndGet();
                    return;
                }
                try {
                    String actual = dump(item.getValue());
                    if (desired == null) {
                        if (!actual.equals(dump(before.get(name))))
                            throw new IOException("Non-target class changed " + name);
                        untouched.incrementAndGet();
                    } else {
                        if (!actual.equals(dump(desired)))
                            throw new IOException("Planned class differs " + name);
                        if (before.containsKey(name) && !owned(name, prefixes)) {
                            var old = methods(dump(before.get(name)));
                            var newer = methods(actual);
                            if (!newer.keySet().containsAll(old.keySet()))
                                throw new IOException("Original methods removed " + name);
                            int localRetained = 0;
                            for (String signature : old.keySet()) {
                                if (old.get(signature).equals(newer.get(signature))) localRetained++;
                            }
                            if (localRetained > 0) retained.addAndGet(localRetained);
                        }
                        planned.incrementAndGet();
                    }
                } catch (IOException e) {
                    throw new UncheckedIOException(e);
                }
            });
        } catch (UncheckedIOException e) {
            throw e.getCause();
        }
        System.out.println("{\"all_class_bodies_checked\":true,\"untouched_classes\":" + untouched.get()
                + ",\"planned_classes\":" + planned.get() + ",\"retained_target_methods\":" + retained.get() + "}");
    }
}
