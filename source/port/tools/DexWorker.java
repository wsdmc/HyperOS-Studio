import brut.androlib.smali.SmaliBuilder;
import com.android.tools.smali.baksmali.Adaptors.ClassDefinition;
import com.android.tools.smali.baksmali.BaksmaliOptions;
import com.android.tools.smali.baksmali.formatter.BaksmaliWriter;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile;
import com.android.tools.smali.dexlib2.iface.ClassDef;
import com.android.tools.smali.dexlib2.writer.builder.DexBuilder;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;
import com.android.tools.smali.smali.smaliFlexLexer;
import com.android.tools.smali.smali.smaliParser;
import com.android.tools.smali.smali.smaliTreeWalker;
import com.android.tools.smali.util.ClassFileNameHandler;
import com.android.tools.smali.util.PathUtil;
import com.google.common.collect.NaturalOrdering;
import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.RandomAccessFile;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.Semaphore;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import org.antlr.runtime.CommonTokenStream;
import org.antlr.runtime.tree.CommonTree;
import org.antlr.runtime.tree.CommonTreeNodeStream;

/**
 * Persistent warm-JVM DEX decoder & parallel smali assembler for HyperOS Studio.
 *
 * <ul>
 *   <li>Eliminates raw non-DEX asset extraction (res/, assets/, lib/, original/, unknown/).</li>
 *   <li>Eliminates per-class getCanonicalFile() + createNewFile() + testCaseSensitivity() storms.</li>
 *   <li>Assembles .smali files in parallel across N threads using DexBuilder ConcurrentHashMap pools.</li>
 *   <li>Writes DEX bytes via in-memory RamRaf + single atomic disk flush (zero RandomAccessFile syscalls).</li>
 *   <li>Supports both warm TCP daemon mode (127.0.0.1:0 + token auth) and standalone CLI fallback mode.</li>
 * </ul>
 */
public final class DexWorker {
    private static final boolean IS_WINDOWS =
            System.getProperty("os.name", "").startsWith("Windows");
    private static final Pattern CLASSES_DEX_PATTERN =
            Pattern.compile("^classes(?:[2-9]|[1-9][0-9]+)?\\.dex$");
    private static final Pattern RESERVED_WIN_NAME_PATTERN =
            Pattern.compile("^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\\..*)?$", Pattern.CASE_INSENSITIVE);
    private static final int MAX_FILENAME_UTF8_BYTES = 249;
    private static final int DECODE_BATCH_SIZE = 32;
    private static final int BUILD_BATCH_SIZE = 16;

    private static final ThreadLocal<DirectBaos> TL_BAOS =
            ThreadLocal.withInitial(() -> new DirectBaos(65536));

    private static final Object UNSAFE;
    private static final Method ALLOCATE_INSTANCE;
    private static final Method PUT_OBJECT;
    private static final long RAF_FIELD_OFFSET;

    static {
        Object u = null;
        Method alloc = null;
        Method putObj = null;
        long off = -1L;
        try {
            Class<?> unsafeCls = Class.forName("sun.misc.Unsafe");
            Field f = unsafeCls.getDeclaredField("theUnsafe");
            f.setAccessible(true);
            u = f.get(null);
            alloc = unsafeCls.getMethod("allocateInstance", Class.class);
            Method offsetMethod = unsafeCls.getMethod("objectFieldOffset", Field.class);
            putObj = unsafeCls.getMethod("putObject", Object.class, long.class, Object.class);
            Field rafField = FileDataStore.class.getDeclaredField("raf");
            off = (Long) offsetMethod.invoke(u, rafField);
        } catch (Throwable ignored) {
            u = null;
            alloc = null;
            putObj = null;
            off = -1L;
        }
        UNSAFE = u;
        ALLOCATE_INSTANCE = alloc;
        PUT_OBJECT = putObj;
        RAF_FIELD_OFFSET = off;
    }

    private DexWorker() {}

    static final class DirectBaos extends ByteArrayOutputStream {
        DirectBaos(int size) {
            super(size);
        }

        byte[] buf() {
            return this.buf;
        }

        int len() {
            return this.count;
        }

        void trimIfHuge() {
            if (this.buf.length > (2 << 20)) {
                this.buf = new byte[65536];
                this.count = 0;
            }
        }
    }

    static final class RamRaf extends RandomAccessFile {
        private byte[] buf;
        private int size;
        private int pos;

        RamRaf(int initialCapacity) throws IOException {
            super(new File(IS_WINDOWS ? "NUL" : "/dev/null"), "r");
            try {
                super.close();
            } catch (IOException ignored) {
            }
            this.buf = new byte[Math.max(65536, initialCapacity)];
            this.size = 0;
            this.pos = 0;
        }

        private void ensureCapacity(int minCap) {
            if (minCap <= buf.length) {
                return;
            }
            long newCap = buf.length;
            while (newCap < minCap) {
                newCap = newCap < (1L << 26) ? (newCap << 1) : (newCap + (1L << 24));
            }
            if (newCap > Integer.MAX_VALUE - 8) {
                newCap = Math.max(minCap, Integer.MAX_VALUE - 8);
            }
            buf = Arrays.copyOf(buf, (int) newCap);
        }

        @Override
        public void seek(long p) throws IOException {
            if (p < 0 || p > Integer.MAX_VALUE) {
                throw new IOException("Invalid DEX seek offset: " + p);
            }
            this.pos = (int) p;
        }

        @Override
        public long getFilePointer() {
            return pos;
        }

        @Override
        public long length() {
            return size;
        }

        @Override
        public void setLength(long newLength) throws IOException {
            if (newLength < 0 || newLength > Integer.MAX_VALUE) {
                throw new IOException("Invalid DEX length: " + newLength);
            }
            int nl = (int) newLength;
            ensureCapacity(nl);
            if (nl > size) {
                Arrays.fill(buf, size, nl, (byte) 0);
            }
            size = nl;
            if (pos > size) {
                pos = size;
            }
        }

        @Override
        public int read() {
            if (pos >= size) {
                return -1;
            }
            return buf[pos++] & 0xFF;
        }

        @Override
        public int read(byte[] b) {
            return read(b, 0, b.length);
        }

        @Override
        public int read(byte[] b, int off, int len) {
            if (len == 0) {
                return 0;
            }
            if (pos >= size) {
                return -1;
            }
            int n = Math.min(len, size - pos);
            System.arraycopy(buf, pos, b, off, n);
            pos += n;
            return n;
        }

        @Override
        public void write(int v) {
            int next = pos + 1;
            ensureCapacity(next);
            if (pos > size) {
                Arrays.fill(buf, size, pos, (byte) 0);
            }
            buf[pos] = (byte) v;
            pos = next;
            if (next > size) {
                size = next;
            }
        }

        @Override
        public void write(byte[] b) {
            write(b, 0, b.length);
        }

        @Override
        public void write(byte[] b, int off, int len) {
            if (len <= 0) {
                return;
            }
            int next = pos + len;
            ensureCapacity(next);
            if (pos > size) {
                Arrays.fill(buf, size, pos, (byte) 0);
            }
            System.arraycopy(b, off, buf, pos, len);
            pos = next;
            if (next > size) {
                size = next;
            }
        }

        @Override
        public void close() {
            // Buffer retained in RAM for atomic single-write flush.
        }

        byte[] rawBuffer() {
            return buf;
        }

        int byteLength() {
            return size;
        }
    }

    private static FileDataStore createRamFileDataStore(RamRaf ramRaf) throws Exception {
        if (UNSAFE == null || ALLOCATE_INSTANCE == null || PUT_OBJECT == null || RAF_FIELD_OFFSET < 0) {
            return null;
        }
        FileDataStore store = (FileDataStore) ALLOCATE_INSTANCE.invoke(UNSAFE, FileDataStore.class);
        PUT_OBJECT.invoke(UNSAFE, store, RAF_FIELD_OFFSET, ramRaf);
        return store;
    }

    // ---- Pure-RAM ClassFileNameHandler equivalent (100% identical naming, 0 disk syscalls) ----

    private static final class RamDir {
        final Path path;
        final Map<String, RamDir> logicalSubdirs = new HashMap<>();
        final Map<String, Integer> lastSuffixMap = new HashMap<>();
        final Set<String> usedPhysicalKeys = new HashSet<>();

        RamDir(Path path) {
            this.path = path;
        }
    }

    private static String normalizeComponent(String name, boolean modifyWinReserved) {
        String s = name;
        if (modifyWinReserved && RESERVED_WIN_NAME_PATTERN.matcher(s).matches()) {
            int dot = s.lastIndexOf('.');
            if (dot < 0) {
                s = s + "#";
            } else {
                StringBuilder sb = new StringBuilder(s.length() + 2);
                sb.append(s, 0, dot).append('#').append(s, dot, s.length());
                s = sb.toString();
            }
        }
        int utf8Len = 0;
        for (int i = 0; i < s.length(); ) {
            int cp = s.codePointAt(i);
            utf8Len += ClassFileNameHandler.utf8Length(cp);
            i += Character.charCount(cp);
        }
        if (utf8Len > MAX_FILENAME_UTF8_BYTES) {
            int toRemove = utf8Len - (MAX_FILENAME_UTF8_BYTES - 1);
            byte[] utf32 = s.getBytes(java.nio.charset.Charset.forName("UTF-32BE"));
            java.nio.IntBuffer ib = ByteBuffer.wrap(utf32).asIntBuffer();
            int cpCount = ib.limit();
            int[] cps = new int[cpCount];
            ib.get(cps);
            int left = cpCount / 2;
            int right = left + 1;
            int removed = ClassFileNameHandler.utf8Length(cps[left]);
            if ((cpCount % 2 == 0) && removed < toRemove) {
                removed += ClassFileNameHandler.utf8Length(cps[right]);
                right = left + 2;
            }
            while (removed < toRemove && (left > 0 || right < cpCount)) {
                if (left > 0) {
                    left--;
                    removed += ClassFileNameHandler.utf8Length(cps[left]);
                }
                if (removed < toRemove && right < cpCount) {
                    removed += ClassFileNameHandler.utf8Length(cps[right]);
                    right++;
                }
            }
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < left; i++) {
                sb.appendCodePoint(cps[i]);
            }
            sb.append('#');
            for (int i = right; i < cpCount; i++) {
                sb.appendCodePoint(cps[i]);
            }
            s = sb.toString();
        }
        return s;
    }

    private static String withDirSuffix(String physBase, int suffix) {
        return suffix > 0 ? (physBase + "." + suffix) : physBase;
    }

    private static String withFileSuffix(String physBase, int suffix) {
        if (suffix <= 0) {
            return physBase;
        }
        String ins = "." + suffix;
        int dot = physBase.lastIndexOf('.');
        if (dot < 0) {
            return physBase + ins;
        }
        StringBuilder sb = new StringBuilder(physBase.length() + ins.length() + 1);
        sb.append(physBase, 0, dot).append(ins).append(physBase, dot, physBase.length());
        return sb.toString();
    }

    private static Path resolveClassPathInRam(
            RamDir root,
            String descriptor,
            boolean caseSensitive,
            boolean modifyWinReserved,
            Set<String> leafDirs) {
        int len = descriptor.length();
        if (len < 3 || descriptor.charAt(0) != 'L' || descriptor.charAt(len - 1) != ';') {
            throw new RuntimeException("Not a valid dalvik class name: " + descriptor);
        }
        int segCount = 1;
        for (int i = 1; i < len - 1; i++) {
            if (descriptor.charAt(i) == '/') {
                segCount++;
            }
        }
        String[] segs = new String[segCount];
        int idx = 0;
        int start = 1;
        for (int i = 1; i < len - 1; i++) {
            if (descriptor.charAt(i) == '/') {
                if (i == start) {
                    throw new RuntimeException("Not a valid dalvik class name: " + descriptor);
                }
                segs[idx++] = descriptor.substring(start, i);
                start = i + 1;
            }
        }
        if (start >= len - 1) {
            throw new RuntimeException("Not a valid dalvik class name: " + descriptor);
        }
        segs[idx] = descriptor.substring(start, len - 1);

        RamDir cur = root;
        for (int i = 0; i < segs.length - 1; i++) {
            String logical = segs[i];
            RamDir next = cur.logicalSubdirs.get(logical);
            if (next == null) {
                String normKey = normalizeComponent(
                        caseSensitive ? logical : logical.toLowerCase(Locale.ROOT),
                        modifyWinReserved);
                String physBase = normalizeComponent(logical, modifyWinReserved);
                int suffix = cur.lastSuffixMap.getOrDefault(normKey, -1);
                String cand;
                String physKey;
                do {
                    suffix++;
                    if (suffix < 0 || suffix > 99999) {
                        throw new IllegalArgumentException("suffix must be in [0, 100000)");
                    }
                    cand = withDirSuffix(physBase, suffix);
                    physKey = caseSensitive ? cand : cand.toLowerCase(Locale.ROOT);
                } while (cur.usedPhysicalKeys.contains(physKey));
                cur.lastSuffixMap.put(normKey, suffix);
                cur.usedPhysicalKeys.add(physKey);
                next = new RamDir(cur.path.resolve(cand));
                cur.logicalSubdirs.put(logical, next);
            }
            cur = next;
        }
        leafDirs.add(cur.path.toString());

        String fileLogical = segs[segs.length - 1] + ".smali";
        String normKey = normalizeComponent(
                caseSensitive ? fileLogical : fileLogical.toLowerCase(Locale.ROOT),
                modifyWinReserved);
        String physBase = normalizeComponent(fileLogical, modifyWinReserved);
        int suffix = cur.lastSuffixMap.getOrDefault(normKey, -1);
        String cand;
        String physKey;
        do {
            suffix++;
            if (suffix < 0 || suffix > 99999) {
                throw new IllegalArgumentException("suffix must be in [0, 100000)");
            }
            cand = withFileSuffix(physBase, suffix);
            physKey = caseSensitive ? cand : cand.toLowerCase(Locale.ROOT);
        } while (cur.usedPhysicalKeys.contains(physKey));
        cur.lastSuffixMap.put(normKey, suffix);
        cur.usedPhysicalKeys.add(physKey);
        return cur.path.resolve(cand);
    }

    private static final class DecodeItem {
        final ClassDef classDef;
        final File targetFile;

        DecodeItem(ClassDef classDef, File targetFile) {
            this.classDef = classDef;
            this.targetFile = targetFile;
        }
    }

    private static int dexEntryOrder(String name) {
        if ("classes.dex".equals(name)) {
            return 1;
        }
        if (name.startsWith("classes") && name.endsWith(".dex")) {
            try {
                return Integer.parseInt(name.substring(7, name.length() - 4));
            } catch (NumberFormatException ignored) {
            }
        }
        return Integer.MAX_VALUE;
    }

    private static byte[] readAllBytes(InputStream in, int sizeHint) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream(Math.max(4096, sizeHint));
        byte[] chunk = new byte[65536];
        int n;
        while ((n = in.read(chunk)) >= 0) {
            out.write(chunk, 0, n);
        }
        return out.toByteArray();
    }

    private static void atomicWriteBytes(Path target, byte[] data, int length) throws IOException {
        Path parent = target.toAbsolutePath().getParent();
        if (parent != null) {
            Files.createDirectories(parent);
        }
        Path tmp = Files.createTempFile(parent, "." + target.getFileName().toString() + ".", ".tmp");
        try {
            try (OutputStream out = Files.newOutputStream(tmp)) {
                out.write(data, 0, length);
            }
            try {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException ignored) {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (Throwable t) {
            try {
                Files.deleteIfExists(tmp);
            } catch (IOException ignored) {
            }
            throw t;
        }
    }

    private static void deleteTreeContents(Path dir) throws IOException {
        if (!Files.exists(dir, LinkOption.NOFOLLOW_LINKS)) {
            return;
        }
        Files.walkFileTree(dir, new SimpleFileVisitor<Path>() {
            @Override
            public FileVisitResult visitFile(Path file, BasicFileAttributes attrs) throws IOException {
                Files.deleteIfExists(file);
                return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult postVisitDirectory(Path d, IOException exc) throws IOException {
                if (exc != null) {
                    throw exc;
                }
                if (!d.equals(dir)) {
                    Files.deleteIfExists(d);
                }
                return FileVisitResult.CONTINUE;
            }
        });
    }

    @SuppressWarnings({"unchecked", "rawtypes"})
    private static Map<String, Object> runDecode(List<String> args, ExecutorService pool, int defaultJobs)
            throws Exception {
        if (args.size() < 2) {
            throw new IllegalArgumentException(
                    "Usage: decode <archive> <out_dir> [--jobs N] [--dex a.dex,b.dex] [--meta-out path] [--incremental]");
        }
        Path archivePath = Paths.get(args.get(0)).toAbsolutePath();
        Path outDir = Paths.get(args.get(1)).toAbsolutePath();
        int jobs = defaultJobs;
        String dexFilterRaw = null;
        Path metaOut = null;
        boolean incremental = false;

        for (int i = 2; i < args.size(); i++) {
            String flag = args.get(i);
            if ("--jobs".equals(flag) && i + 1 < args.size()) {
                jobs = Math.max(1, Integer.parseInt(args.get(++i)));
            } else if ("--dex".equals(flag) && i + 1 < args.size()) {
                dexFilterRaw = args.get(++i);
            } else if ("--meta-out".equals(flag) && i + 1 < args.size()) {
                metaOut = Paths.get(args.get(++i)).toAbsolutePath();
            } else if ("--incremental".equals(flag)) {
                incremental = true;
            } else {
                throw new IllegalArgumentException("Unknown decode argument: " + flag);
            }
        }

        if (!Files.isRegularFile(archivePath, LinkOption.NOFOLLOW_LINKS)) {
            throw new IOException("Archive is not a regular file: " + archivePath);
        }

        Set<String> requestedDex = null;
        if (dexFilterRaw != null && !dexFilterRaw.trim().isEmpty()) {
            requestedDex = new LinkedHashSet<>();
            for (String part : dexFilterRaw.split(",")) {
                String trimmed = part.trim();
                if (!trimmed.isEmpty()) {
                    if (!CLASSES_DEX_PATTERN.matcher(trimmed).matches()) {
                        throw new IllegalArgumentException("Invalid DEX entry name: " + trimmed);
                    }
                    requestedDex.add(trimmed);
                }
            }
            if (requestedDex.isEmpty()) {
                throw new IllegalArgumentException("Empty --dex filter");
            }
        }

        if (!incremental && Files.exists(outDir, LinkOption.NOFOLLOW_LINKS)) {
            deleteTreeContents(outDir);
        }
        Files.createDirectories(outDir);

        boolean caseSensitive = PathUtil.testCaseSensitivity(outDir.toFile());
        boolean modifyWinReserved = IS_WINDOWS;

        List<String> allDexNames = new ArrayList<>();
        Map<String, ZipEntry> dexZipEntries = new LinkedHashMap<>();
        ZipEntry manifestEntry = null;

        Map<String, Map<String, Object>> dexMetaMap = new LinkedHashMap<>();
        List<DecodeItem> allItems = new ArrayList<>(4096);
        Set<String> leafDirs = new LinkedHashSet<>();
        int minInferredApi = 0;

        try (ZipFile zf = new ZipFile(archivePath.toFile())) {
            Set<String> seenZipNames = new HashSet<>();
            Enumeration<? extends ZipEntry> entries = zf.entries();
            while (entries.hasMoreElements()) {
                ZipEntry ze = entries.nextElement();
                String name = ze.getName();
                if (!seenZipNames.add(name)) {
                    throw new IOException("Duplicate ZIP entry in archive: " + name);
                }
                if ("AndroidManifest.xml".equals(name) && !ze.isDirectory()) {
                    manifestEntry = ze;
                } else if (!ze.isDirectory() && CLASSES_DEX_PATTERN.matcher(name).matches()) {
                    allDexNames.add(name);
                    dexZipEntries.put(name, ze);
                }
            }

            allDexNames.sort(Comparator.comparingInt(DexWorker::dexEntryOrder).thenComparing(Comparator.naturalOrder()));

            List<String> selectedDexNames;
            if (requestedDex != null) {
                for (String req : requestedDex) {
                    if (!dexZipEntries.containsKey(req)) {
                        throw new IOException("Requested DEX entry missing in archive: " + req);
                    }
                }
                selectedDexNames = new ArrayList<>();
                for (String name : allDexNames) {
                    if (requestedDex.contains(name)) {
                        selectedDexNames.add(name);
                    }
                }
            } else {
                selectedDexNames = new ArrayList<>(allDexNames);
            }

            // Record header version/API for ALL classes*.dex in the archive so finalize always knows them.
            for (String dexName : allDexNames) {
                ZipEntry ze = dexZipEntries.get(dexName);
                byte[] hdr = new byte[8];
                try (InputStream in = zf.getInputStream(ze)) {
                    int read = 0;
                    while (read < 8) {
                        int r = in.read(hdr, read, 8 - read);
                        if (r < 0) {
                            break;
                        }
                        read += r;
                    }
                    if (read < 8 || hdr[0] != 'd' || hdr[1] != 'e' || hdr[2] != 'x' || hdr[3] != '\n' || hdr[7] != 0) {
                        throw new IOException("Invalid DEX header in " + dexName);
                    }
                }
                String verStr = new String(hdr, 4, 3, StandardCharsets.US_ASCII);
                int api = versionStringToApi(verStr);
                Map<String, Object> info = new LinkedHashMap<>();
                info.put("version", verStr);
                info.put("api", api);
                dexMetaMap.put(dexName, info);
                if (api > 0 && (minInferredApi == 0 || api < minInferredApi)) {
                    minInferredApi = api;
                }
            }

            if (manifestEntry != null) {
                Path manifestOut = outDir.resolve("AndroidManifest.xml");
                if (!incremental || !Files.exists(manifestOut, LinkOption.NOFOLLOW_LINKS)) {
                    byte[] manifestBytes;
                    try (InputStream in = zf.getInputStream(manifestEntry)) {
                        manifestBytes = readAllBytes(in, (int) Math.max(4096L, manifestEntry.getSize()));
                    }
                    atomicWriteBytes(manifestOut, manifestBytes, manifestBytes.length);
                }
            }

            for (String dexName : selectedDexNames) {
                ZipEntry ze = dexZipEntries.get(dexName);
                byte[] dexBytes;
                try (InputStream in = zf.getInputStream(ze)) {
                    dexBytes = readAllBytes(in, (int) Math.max(65536L, ze.getSize()));
                }
                int offset = 0;
                int subIndex = 1;
                while (offset < dexBytes.length) {
                    DexBackedDexFile dexFile = new DexBackedDexFile(dexBytes, offset);
                    int dexApi = dexFile.opcodes.api;
                    if (dexApi > 0 && (minInferredApi == 0 || dexApi < minInferredApi)) {
                        minInferredApi = dexApi;
                    }
                    String folderName;
                    if (subIndex == 1 && "classes.dex".equals(dexName)) {
                        folderName = "smali";
                    } else {
                        String stem = dexName.substring(0, dexName.lastIndexOf('.')).replace('/', '@');
                        folderName = "smali_" + stem + (subIndex > 1 ? Integer.toString(subIndex) : "");
                    }
                    Path smaliRoot = outDir.resolve(folderName);
                    if (Files.exists(smaliRoot, LinkOption.NOFOLLOW_LINKS)) {
                        deleteTreeContents(smaliRoot);
                    }
                    Files.createDirectories(smaliRoot);

                    List<?> rawClasses = dexFile.classSection;
                    Object[] sorted = rawClasses.toArray();
                    Arrays.sort(sorted, (Comparator) NaturalOrdering.INSTANCE);

                    RamDir ramRoot = new RamDir(smaliRoot);
                    for (Object obj : sorted) {
                        ClassDef classDef = (ClassDef) obj;
                        Path targetPath = resolveClassPathInRam(
                                ramRoot, classDef.getType(), caseSensitive, modifyWinReserved, leafDirs);
                        allItems.add(new DecodeItem(classDef, targetPath.toFile()));
                    }

                    offset += dexFile.fileSize;
                    subIndex++;
                }
            }

            for (String dirStr : leafDirs) {
                Files.createDirectories(Paths.get(dirStr));
            }

            if (!allItems.isEmpty()) {
                int batchSize = Math.max(8, Math.min(DECODE_BATCH_SIZE, (allItems.size() + jobs * 4 - 1) / (jobs * 4)));
                List<Future<Void>> futures = new ArrayList<>((allItems.size() + batchSize - 1) / batchSize);
                for (int i = 0; i < allItems.size(); i += batchSize) {
                    final int from = i;
                    final int to = Math.min(allItems.size(), i + batchSize);
                    futures.add(pool.submit(() -> {
                        BaksmaliOptions options = new BaksmaliOptions();
                        options.localsDirective = true;
                        options.sequentialLabels = true;
                        options.debugInfo = true;
                        DirectBaos baos = TL_BAOS.get();
                        try {
                            for (int idx = from; idx < to; idx++) {
                                DecodeItem item = allItems.get(idx);
                                baos.reset();
                                try (OutputStreamWriter osw = new OutputStreamWriter(baos, StandardCharsets.UTF_8)) {
                                    BaksmaliWriter bw = new BaksmaliWriter(osw);
                                    ClassDefinition cd = new ClassDefinition(options, item.classDef);
                                    cd.writeTo(bw);
                                    bw.writer.flush();
                                }
                                File parentDir = item.targetFile.getParentFile();
                                if (parentDir != null && !parentDir.isDirectory()) {
                                    Files.createDirectories(parentDir.toPath());
                                }
                                try (FileOutputStream fos = new FileOutputStream(item.targetFile)) {
                                    fos.write(baos.buf(), 0, baos.len());
                                }
                            }
                        } finally {
                            baos.trimIfHuge();
                        }
                        return null;
                    }));
                }
                waitAll(futures);
            }

            Path ymlPath = outDir.resolve("apktool.yml");
            if (!Files.exists(ymlPath, LinkOption.NOFOLLOW_LINKS)) {
                int sdk = minInferredApi > 0 ? minInferredApi : 29;
                String yml = "version: 3.0.3\n"
                        + "apkFileName: " + archivePath.getFileName().toString() + "\n"
                        + "sdkInfo:\n"
                        + "  minSdkVersion: " + sdk + "\n"
                        + "doNotCompress:\n"
                        + "- arsc\n"
                        + "- dex\n";
                byte[] ymlBytes = yml.getBytes(StandardCharsets.UTF_8);
                atomicWriteBytes(ymlPath, ymlBytes, ymlBytes.length);
            }

            List<String> finalDecoded = new ArrayList<>(selectedDexNames);
            if (incremental && metaOut != null && Files.isRegularFile(metaOut, LinkOption.NOFOLLOW_LINKS)) {
                try {
                    String prevJson = Files.readString(metaOut, StandardCharsets.UTF_8);
                    Object parsed = MiniJson.parse(prevJson);
                    if (parsed instanceof Map) {
                        Object prevList = ((Map<?, ?>) parsed).get("decoded_dex");
                        if (prevList instanceof List) {
                            LinkedHashSet<String> merged = new LinkedHashSet<>();
                            for (Object o : (List<?>) prevList) {
                                if (o instanceof String) {
                                    merged.add((String) o);
                                }
                            }
                            merged.addAll(selectedDexNames);
                            finalDecoded = new ArrayList<>();
                            for (String d : allDexNames) {
                                if (merged.contains(d)) {
                                    finalDecoded.add(d);
                                }
                            }
                        }
                    }
                } catch (Exception ignored) {
                }
            }

            Map<String, Object> result = new LinkedHashMap<>();
            result.put("selective", finalDecoded.size() < allDexNames.size());
            result.put("all_dex", allDexNames);
            result.put("decoded_dex", finalDecoded);
            result.put("classes_decoded", allItems.size());
            result.put("dex", dexMetaMap);

            if (metaOut != null) {
                byte[] metaBytes = (MiniJson.stringify(result) + "\n").getBytes(StandardCharsets.UTF_8);
                atomicWriteBytes(metaOut, metaBytes, metaBytes.length);
            }
            return result;
        }
    }

    private static int versionStringToApi(String verStr) throws IOException {
        switch (verStr) {
            case "035":
                return 23;
            case "037":
                return 25;
            case "038":
                return 27;
            case "039":
                return 29;
            case "040":
                return 34;
            case "041":
                return 35;
            default:
                throw new IOException("Unsupported DEX version: " + verStr);
        }
    }

    private static boolean parseAndInternSmaliFile(Path file, int effectiveApi, SmaliBuilder stdBuilder, DexBuilder dexBuilder)
            throws Exception {
        if (effectiveApi <= 29) {
            return stdBuilder.buildFile(file.toFile(), dexBuilder);
        }
        try (InputStreamReader reader = new InputStreamReader(Files.newInputStream(file), StandardCharsets.UTF_8)) {
            smaliFlexLexer lexer = new smaliFlexLexer(reader, effectiveApi);
            lexer.sourceFile = file.toFile();
            CommonTokenStream tokens = new CommonTokenStream(lexer);
            smaliParser parser = new smaliParser(tokens);
            Opcodes opcodes = new Opcodes(effectiveApi);
            var result = parser.smali_file();
            if (parser.state.syntaxErrors > 0 || lexer.lexerErrors > 0) {
                return false;
            }
            CommonTree tree = result.tree;
            CommonTreeNodeStream treeStream = new CommonTreeNodeStream(tree);
            treeStream.tokens = tokens;
            smaliTreeWalker dexGen = new smaliTreeWalker(treeStream);
            dexGen.opcodes = opcodes;
            dexGen.dexBuilder = dexBuilder;
            dexGen.smali_file();
            return dexGen.state.syntaxErrors == 0;
        }
    }

    private static void buildSingleDex(Path smaliDir, Path outDex, int api, int jobs, ExecutorService pool)
            throws Exception {
        if (!Files.isDirectory(smaliDir, LinkOption.NOFOLLOW_LINKS)) {
            throw new IOException("Smali directory does not exist: " + smaliDir);
        }
        // DEX v41 (api >= 35) uses a 120-byte container header not supported by dexlib2 3.0.x DexWriter (112-byte);
        // clamp >=35 to 29 matching Apktool 3.0.3 SmaliBuilder, while preserving 23..34 (035..040).
        int effectiveApi = api >= 35 ? 29 : (api <= 0 ? 29 : api);

        List<Path> smaliFiles = new ArrayList<>(4096);
        Files.walkFileTree(smaliDir, new SimpleFileVisitor<Path>() {
            @Override
            public FileVisitResult preVisitDirectory(Path dir, BasicFileAttributes attrs) throws IOException {
                if (attrs.isSymbolicLink()) {
                    throw new IOException("Symlink directory rejected in smali tree: " + dir);
                }
                return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFile(Path file, BasicFileAttributes attrs) throws IOException {
                if (attrs.isSymbolicLink()) {
                    throw new IOException("Symlink file rejected in smali tree: " + file);
                }
                if (attrs.isRegularFile() && file.getFileName().toString().endsWith(".smali")) {
                    smaliFiles.add(file);
                }
                return FileVisitResult.CONTINUE;
            }
        });
        smaliFiles.sort(Comparator.comparing(Path::toString));

        DexBuilder dexBuilder = new DexBuilder(new Opcodes(effectiveApi));
        SmaliBuilder stdBuilder = effectiveApi <= 29 ? new SmaliBuilder(effectiveApi) : null;

        if (!smaliFiles.isEmpty()) {
            int batchSize = Math.max(4, Math.min(BUILD_BATCH_SIZE, (smaliFiles.size() + jobs * 4 - 1) / (jobs * 4)));
            List<Future<Void>> futures = new ArrayList<>((smaliFiles.size() + batchSize - 1) / batchSize);
            AtomicBoolean cancelled = new AtomicBoolean(false);
            for (int i = 0; i < smaliFiles.size(); i += batchSize) {
                final int from = i;
                final int to = Math.min(smaliFiles.size(), i + batchSize);
                futures.add(pool.submit(() -> {
                    for (int idx = from; idx < to; idx++) {
                        if (cancelled.get()) {
                            return null;
                        }
                        Path sf = smaliFiles.get(idx);
                        boolean ok;
                        try {
                            ok = parseAndInternSmaliFile(sf, effectiveApi, stdBuilder, dexBuilder);
                        } catch (Throwable t) {
                            cancelled.set(true);
                            throw new IOException("Failed to assemble smali file: " + sf, t);
                        }
                        if (!ok) {
                            cancelled.set(true);
                            throw new IOException("Syntax/semantic error assembling smali file: " + sf);
                        }
                    }
                    return null;
                }));
            }
            waitAll(futures);
        }

        int estBytes = Math.max(262144, smaliFiles.size() * 1400);
        RamRaf ramRaf = new RamRaf(estBytes);
        FileDataStore ramStore = createRamFileDataStore(ramRaf);
        if (ramStore != null) {
            dexBuilder.writeTo(ramStore);
            int len = ramRaf.byteLength();
            byte[] raw = ramRaf.rawBuffer();
            verifyBuiltDexBytes(raw, len, outDex);
            atomicWriteBytes(outDex, raw, len);
        } else {
            Path parent = outDex.toAbsolutePath().getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Path tmp = Files.createTempFile(parent, "." + outDex.getFileName().toString() + ".", ".tmp");
            try {
                FileDataStore fileStore = new FileDataStore(tmp.toFile());
                dexBuilder.writeTo(fileStore);
                byte[] raw = Files.readAllBytes(tmp);
                verifyBuiltDexBytes(raw, raw.length, outDex);
                try {
                    Files.move(tmp, outDex, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
                } catch (AtomicMoveNotSupportedException ignored) {
                    Files.move(tmp, outDex, StandardCopyOption.REPLACE_EXISTING);
                }
            } catch (Throwable t) {
                try {
                    Files.deleteIfExists(tmp);
                } catch (IOException ignored) {
                }
                throw t;
            }
        }
    }

    private static void verifyBuiltDexBytes(byte[] raw, int len, Path outDex) throws IOException {
        if (len < 112 || raw[0] != 'd' || raw[1] != 'e' || raw[2] != 'x' || raw[3] != '\n' || raw[7] != 0) {
            throw new IOException("Generated invalid DEX header for " + outDex);
        }
        int headerSize = (raw[0x20] & 0xFF)
                | ((raw[0x21] & 0xFF) << 8)
                | ((raw[0x22] & 0xFF) << 16)
                | ((raw[0x23] & 0xFF) << 24);
        if (headerSize != len) {
            throw new IOException("Generated DEX size mismatch (" + headerSize + " != " + len + ") for " + outDex);
        }
    }

    private static Map<String, Object> runBuild(List<String> args, ExecutorService pool, int defaultJobs)
            throws Exception {
        if (args.size() < 2) {
            throw new IllegalArgumentException("Usage: build <smali_dir> <out_dex> [--api N] [--jobs N]");
        }
        Path smaliDir = Paths.get(args.get(0)).toAbsolutePath();
        Path outDex = Paths.get(args.get(1)).toAbsolutePath();
        int api = 29;
        int jobs = defaultJobs;
        for (int i = 2; i < args.size(); i++) {
            String flag = args.get(i);
            if ("--api".equals(flag) && i + 1 < args.size()) {
                api = Integer.parseInt(args.get(++i));
            } else if ("--jobs".equals(flag) && i + 1 < args.size()) {
                jobs = Math.max(1, Integer.parseInt(args.get(++i)));
            } else {
                throw new IllegalArgumentException("Unknown build argument: " + flag);
            }
        }
        buildSingleDex(smaliDir, outDex, api, jobs, pool);
        Map<String, Object> res = new LinkedHashMap<>();
        res.put("out_dex", outDex.toString());
        res.put("bytes", Files.size(outDex));
        return res;
    }

    private static Map<String, Object> runBuildBatch(List<String> args, ExecutorService pool, int defaultJobs)
            throws Exception {
        int jobs = defaultJobs;
        List<String[]> items = new ArrayList<>();
        for (int i = 0; i < args.size(); i++) {
            String flag = args.get(i);
            if ("--jobs".equals(flag) && i + 1 < args.size()) {
                jobs = Math.max(1, Integer.parseInt(args.get(++i)));
            } else if ("--item".equals(flag) && i + 3 < args.size()) {
                items.add(new String[] {args.get(++i), args.get(++i), args.get(++i)});
            } else {
                throw new IllegalArgumentException("Unknown build-batch argument: " + flag);
            }
        }
        if (items.isEmpty()) {
            throw new IllegalArgumentException("build-batch requires at least one --item <smali_dir> <out_dex> <api>");
        }
        for (String[] item : items) {
            Path smaliDir = Paths.get(item[0]).toAbsolutePath();
            Path outDex = Paths.get(item[1]).toAbsolutePath();
            int api = Integer.parseInt(item[2]);
            buildSingleDex(smaliDir, outDex, api, jobs, pool);
        }
        Map<String, Object> res = new LinkedHashMap<>();
        res.put("built_count", items.size());
        return res;
    }

    private static <T> void waitAll(List<Future<T>> futures) throws Exception {
        Throwable first = null;
        for (Future<T> fut : futures) {
            try {
                fut.get();
            } catch (ExecutionException ee) {
                if (first == null) {
                    first = ee.getCause() != null ? ee.getCause() : ee;
                }
            } catch (Throwable t) {
                if (first == null) {
                    first = t;
                }
            }
        }
        if (first != null) {
            if (first instanceof Exception) {
                throw (Exception) first;
            }
            throw new RuntimeException(first);
        }
    }

    private static ExecutorService newWorkerPool(int threads) {
        AtomicInteger seq = new AtomicInteger(1);
        ThreadFactory tf = r -> {
            Thread t = new Thread(r, "op13-dex-worker-" + seq.getAndIncrement());
            t.setDaemon(true);
            return t;
        };
        return Executors.newFixedThreadPool(Math.max(1, threads), tf);
    }

    // ---- Persistent TCP Daemon ----

    private static int runDaemon(List<String> args) throws Exception {
        Path portFile = null;
        String token = null;
        int defaultThreads = Math.max(4, Math.min(16, Runtime.getRuntime().availableProcessors()));
        int maxConcurrentJobs = 2;

        for (int i = 0; i < args.size(); i++) {
            String flag = args.get(i);
            if ("--port-file".equals(flag) && i + 1 < args.size()) {
                portFile = Paths.get(args.get(++i)).toAbsolutePath();
            } else if ("--token".equals(flag) && i + 1 < args.size()) {
                token = args.get(++i);
            } else if (("--threads".equals(flag) || "--jobs".equals(flag)) && i + 1 < args.size()) {
                defaultThreads = Math.max(1, Integer.parseInt(args.get(++i)));
            } else if (("--max-concurrent-jobs".equals(flag) || "--max-concurrent".equals(flag)) && i + 1 < args.size()) {
                maxConcurrentJobs = Math.max(1, Integer.parseInt(args.get(++i)));
            } else {
                throw new IllegalArgumentException("Unknown daemon argument: " + flag);
            }
        }
        if (portFile == null || token == null || token.isEmpty()) {
            throw new IllegalArgumentException("Daemon requires --port-file <path> and --token <secret>");
        }

        final byte[] expectedTokenBytes = token.getBytes(StandardCharsets.UTF_8);
        final int workerThreads = defaultThreads;
        final ExecutorService workerPool = newWorkerPool(workerThreads);
        final Semaphore jobSemaphore = new Semaphore(maxConcurrentJobs);
        final AtomicBoolean running = new AtomicBoolean(true);
        final ExecutorService connPool = Executors.newCachedThreadPool(r -> {
            Thread t = new Thread(r, "op13-dex-conn");
            t.setDaemon(true);
            return t;
        });

        try (ServerSocket server = new ServerSocket(0, 64, InetAddress.getByName("127.0.0.1"))) {
            int port = server.getLocalPort();
            byte[] portBytes = (port + "\n").getBytes(StandardCharsets.UTF_8);
            atomicWriteBytes(portFile, portBytes, portBytes.length);

            while (running.get()) {
                final Socket client;
                try {
                    client = server.accept();
                } catch (IOException acceptErr) {
                    if (!running.get()) {
                        break;
                    }
                    continue;
                }
                connPool.submit(() -> handleClient(
                        client, server, expectedTokenBytes, workerPool, workerThreads, jobSemaphore, running));
            }
        } finally {
            connPool.shutdownNow();
            workerPool.shutdownNow();
        }
        return 0;
    }

    @SuppressWarnings("unchecked")
    private static void handleClient(
            Socket client,
            ServerSocket server,
            byte[] expectedTokenBytes,
            ExecutorService workerPool,
            int workerThreads,
            Semaphore jobSemaphore,
            AtomicBoolean running) {
        try (Socket sock = client;
             BufferedReader reader = new BufferedReader(
                     new InputStreamReader(sock.getInputStream(), StandardCharsets.UTF_8));
             BufferedWriter writer = new BufferedWriter(
                     new OutputStreamWriter(sock.getOutputStream(), StandardCharsets.UTF_8))) {
            sock.setTcpNoDelay(true);
            String line = reader.readLine();
            if (line == null || line.isEmpty()) {
                return;
            }
            Map<String, Object> resp = new LinkedHashMap<>();
            boolean shouldShutdown = false;
            try {
                Object parsed = MiniJson.parse(line);
                if (!(parsed instanceof Map)) {
                    throw new IllegalArgumentException("Expected JSON object request");
                }
                Map<String, Object> req = (Map<String, Object>) parsed;
                String reqToken = req.get("token") instanceof String ? (String) req.get("token") : "";
                if (!MessageDigest.isEqual(expectedTokenBytes, reqToken.getBytes(StandardCharsets.UTF_8))) {
                    resp.put("ok", false);
                    resp.put("exit_code", 403);
                    resp.put("error", "unauthorized");
                } else {
                    String cmd = req.get("cmd") instanceof String ? (String) req.get("cmd") : "";
                    List<String> cmdArgs = new ArrayList<>();
                    Object rawArgs = req.get("args");
                    if (rawArgs instanceof List) {
                        for (Object o : (List<?>) rawArgs) {
                            cmdArgs.add(o == null ? "" : o.toString());
                        }
                    }
                    if ("ping".equals(cmd)) {
                        resp.put("ok", true);
                        resp.put("exit_code", 0);
                    } else if ("shutdown".equals(cmd)) {
                        resp.put("ok", true);
                        resp.put("exit_code", 0);
                        shouldShutdown = true;
                    } else if ("decode".equals(cmd) || "build".equals(cmd) || "build-batch".equals(cmd)) {
                        jobSemaphore.acquire();
                        try {
                            Map<String, Object> result;
                            if ("decode".equals(cmd)) {
                                result = runDecode(cmdArgs, workerPool, workerThreads);
                            } else if ("build".equals(cmd)) {
                                result = runBuild(cmdArgs, workerPool, workerThreads);
                            } else {
                                result = runBuildBatch(cmdArgs, workerPool, workerThreads);
                            }
                            resp.put("ok", true);
                            resp.put("exit_code", 0);
                            resp.put("result", result);
                        } finally {
                            jobSemaphore.release();
                        }
                    } else {
                        resp.put("ok", false);
                        resp.put("exit_code", 2);
                        resp.put("error", "Unknown command: " + cmd);
                    }
                }
            } catch (Throwable t) {
                resp.put("ok", false);
                resp.put("exit_code", 1);
                String msg = t.getMessage();
                if (t.getCause() != null && t.getCause().getMessage() != null) {
                    msg = (msg != null ? msg + ": " : "") + t.getCause().getMessage();
                }
                resp.put("error", msg != null ? msg : t.toString());
            }
            writer.write(MiniJson.stringify(resp));
            writer.write('\n');
            writer.flush();
            if (shouldShutdown && running.compareAndSet(true, false)) {
                try {
                    server.close();
                } catch (IOException ignored) {
                }
            }
        } catch (IOException ignored) {
        }
    }

    // ---- Minimal Zero-Dependency RFC 8259 JSON Parser & Serializer ----

    static final class MiniJson {
        private final String s;
        private int p;

        private MiniJson(String s) {
            this.s = s;
            this.p = 0;
        }

        static Object parse(String text) {
            MiniJson mj = new MiniJson(text);
            Object val = mj.readValue();
            mj.skipWs();
            if (mj.p != mj.s.length()) {
                throw new IllegalArgumentException("Trailing JSON characters at " + mj.p);
            }
            return val;
        }

        private void skipWs() {
            while (p < s.length()) {
                char c = s.charAt(p);
                if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
                    p++;
                } else {
                    break;
                }
            }
        }

        private Object readValue() {
            skipWs();
            if (p >= s.length()) {
                throw new IllegalArgumentException("Unexpected end of JSON");
            }
            char c = s.charAt(p);
            if (c == '{') {
                return readObject();
            }
            if (c == '[') {
                return readArray();
            }
            if (c == '"') {
                return readString();
            }
            if (s.startsWith("true", p)) {
                p += 4;
                return Boolean.TRUE;
            }
            if (s.startsWith("false", p)) {
                p += 5;
                return Boolean.FALSE;
            }
            if (s.startsWith("null", p)) {
                p += 4;
                return null;
            }
            return readNumber();
        }

        private Map<String, Object> readObject() {
            p++; // '{'
            Map<String, Object> map = new LinkedHashMap<>();
            skipWs();
            if (p < s.length() && s.charAt(p) == '}') {
                p++;
                return map;
            }
            while (true) {
                skipWs();
                if (p >= s.length() || s.charAt(p) != '"') {
                    throw new IllegalArgumentException("Expected JSON key at " + p);
                }
                String key = readString();
                skipWs();
                if (p >= s.length() || s.charAt(p) != ':') {
                    throw new IllegalArgumentException("Expected ':' at " + p);
                }
                p++;
                Object val = readValue();
                map.put(key, val);
                skipWs();
                if (p >= s.length()) {
                    throw new IllegalArgumentException("Unterminated JSON object");
                }
                char ch = s.charAt(p++);
                if (ch == '}') {
                    return map;
                }
                if (ch != ',') {
                    throw new IllegalArgumentException("Expected ',' or '}' at " + (p - 1));
                }
            }
        }

        private List<Object> readArray() {
            p++; // '['
            List<Object> list = new ArrayList<>();
            skipWs();
            if (p < s.length() && s.charAt(p) == ']') {
                p++;
                return list;
            }
            while (true) {
                list.add(readValue());
                skipWs();
                if (p >= s.length()) {
                    throw new IllegalArgumentException("Unterminated JSON array");
                }
                char ch = s.charAt(p++);
                if (ch == ']') {
                    return list;
                }
                if (ch != ',') {
                    throw new IllegalArgumentException("Expected ',' or ']' at " + (p - 1));
                }
            }
        }

        private String readString() {
            p++; // '"'
            StringBuilder sb = new StringBuilder();
            while (p < s.length()) {
                char c = s.charAt(p++);
                if (c == '"') {
                    return sb.toString();
                }
                if (c == '\\') {
                    if (p >= s.length()) {
                        throw new IllegalArgumentException("Unterminated string escape");
                    }
                    char esc = s.charAt(p++);
                    switch (esc) {
                        case '"':
                        case '\\':
                        case '/':
                            sb.append(esc);
                            break;
                        case 'b':
                            sb.append('\b');
                            break;
                        case 'f':
                            sb.append('\f');
                            break;
                        case 'n':
                            sb.append('\n');
                            break;
                        case 'r':
                            sb.append('\r');
                            break;
                        case 't':
                            sb.append('\t');
                            break;
                        case 'u':
                            if (p + 4 > s.length()) {
                                throw new IllegalArgumentException("Short \\u escape");
                            }
                            sb.append((char) Integer.parseInt(s.substring(p, p + 4), 16));
                            p += 4;
                            break;
                        default:
                            throw new IllegalArgumentException("Invalid escape: \\" + esc);
                    }
                } else {
                    sb.append(c);
                }
            }
            throw new IllegalArgumentException("Unterminated JSON string");
        }

        private Number readNumber() {
            int start = p;
            if (p < s.length() && (s.charAt(p) == '-' || s.charAt(p) == '+')) {
                p++;
            }
            boolean isFloat = false;
            while (p < s.length()) {
                char c = s.charAt(p);
                if (c >= '0' && c <= '9') {
                    p++;
                } else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') {
                    isFloat = true;
                    p++;
                } else {
                    break;
                }
            }
            String raw = s.substring(start, p);
            if (isFloat) {
                return Double.parseDouble(raw);
            }
            long lv = Long.parseLong(raw);
            if (lv >= Integer.MIN_VALUE && lv <= Integer.MAX_VALUE) {
                return (int) lv;
            }
            return lv;
        }

        static String stringify(Object obj) {
            StringBuilder sb = new StringBuilder(256);
            writeJson(sb, obj);
            return sb.toString();
        }

        private static void writeJson(StringBuilder sb, Object obj) {
            if (obj == null) {
                sb.append("null");
            } else if (obj instanceof Boolean || obj instanceof Number) {
                sb.append(obj.toString());
            } else if (obj instanceof String) {
                writeString(sb, (String) obj);
            } else if (obj instanceof Map) {
                sb.append('{');
                boolean first = true;
                for (Map.Entry<?, ?> e : ((Map<?, ?>) obj).entrySet()) {
                    if (!first) {
                        sb.append(',');
                    }
                    first = false;
                    writeString(sb, String.valueOf(e.getKey()));
                    sb.append(':');
                    writeJson(sb, e.getValue());
                }
                sb.append('}');
            } else if (obj instanceof Iterable) {
                sb.append('[');
                boolean first = true;
                for (Object item : (Iterable<?>) obj) {
                    if (!first) {
                        sb.append(',');
                    }
                    first = false;
                    writeJson(sb, item);
                }
                sb.append(']');
            } else {
                writeString(sb, obj.toString());
            }
        }

        private static void writeString(StringBuilder sb, String str) {
            sb.append('"');
            for (int i = 0; i < str.length(); i++) {
                char c = str.charAt(i);
                switch (c) {
                    case '"':
                        sb.append("\\\"");
                        break;
                    case '\\':
                        sb.append("\\\\");
                        break;
                    case '\b':
                        sb.append("\\b");
                        break;
                    case '\f':
                        sb.append("\\f");
                        break;
                    case '\n':
                        sb.append("\\n");
                        break;
                    case '\r':
                        sb.append("\\r");
                        break;
                    case '\t':
                        sb.append("\\t");
                        break;
                    default:
                        if (c < 0x20) {
                            sb.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
                        } else {
                            sb.append(c);
                        }
                        break;
                }
            }
            sb.append('"');
        }
    }

    public static void main(String[] rawArgs) {
        if (rawArgs.length == 0) {
            System.err.println("Usage: DexWorker <--daemon ... | decode ... | build ... | build-batch ...>");
            System.exit(2);
        }
        List<String> argList = Arrays.asList(rawArgs);
        try {
            if ("--daemon".equals(argList.get(0))) {
                int rc = runDaemon(argList.subList(1, argList.size()));
                System.exit(rc);
            }
            String cmd = argList.get(0);
            List<String> subArgs = argList.subList(1, argList.size());
            int defaultJobs = Math.max(2, Math.min(12, Runtime.getRuntime().availableProcessors()));
            for (int i = 0; i < subArgs.size() - 1; i++) {
                if ("--jobs".equals(subArgs.get(i))) {
                    defaultJobs = Math.max(1, Integer.parseInt(subArgs.get(i + 1)));
                    break;
                }
            }
            ExecutorService pool = newWorkerPool(defaultJobs);
            try {
                if ("decode".equals(cmd)) {
                    runDecode(subArgs, pool, defaultJobs);
                } else if ("build".equals(cmd)) {
                    runBuild(subArgs, pool, defaultJobs);
                } else if ("build-batch".equals(cmd)) {
                    runBuildBatch(subArgs, pool, defaultJobs);
                } else {
                    System.err.println("Unknown DexWorker command: " + cmd);
                    System.exit(2);
                }
            } finally {
                pool.shutdownNow();
            }
        } catch (Throwable t) {
            System.err.println("DexWorker error: " + (t.getMessage() != null ? t.getMessage() : t.toString()));
            t.printStackTrace(System.err);
            System.exit(1);
        }
    }
}
