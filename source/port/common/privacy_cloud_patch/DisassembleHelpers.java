import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import com.android.tools.smali.baksmali.Baksmali;
import com.android.tools.smali.baksmali.BaksmaliOptions;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile;
import com.android.tools.smali.dexlib2.iface.ClassDef;
import com.android.tools.smali.util.ClassFileNameHandler;

/** Uses the original Apktool 3.0.3's own dexlib; reads only generated DEX. */
public final class DisassembleHelpers {
    public static void main(String[] args) throws Exception {
        DexBackedDexFile dex = new DexBackedDexFile(Files.readAllBytes(Path.of(args[0])), 0);
        BaksmaliOptions options = new BaksmaliOptions();
        options.localsDirective = true;
        options.sequentialLabels = true;
        options.debugInfo = false;
        File directory = new File(args[1]);
        directory.mkdirs();
        ClassFileNameHandler names = new ClassFileNameHandler(directory);
        for (Object object : dex.classSection) {
            ClassDef type = (ClassDef) object;
            if (!type.getType().startsWith("Lorg/oneplus13/port/securityui/"))
                throw new IllegalStateException("Unexpected generated class " + type.getType());
            if (!Baksmali.access$000(type, names, options))
                throw new IllegalStateException("Disassembly failed " + type.getType());
        }
    }
}
