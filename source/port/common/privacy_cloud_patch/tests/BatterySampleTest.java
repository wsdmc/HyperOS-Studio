import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Arrays;

/** Exercises the shipped Sample reader, not a copied calculation. */
public final class BatterySampleTest {
    private static int assertions;
    private static final Class<?> SAMPLE;
    private static final Method READ;
    static {
        try {
            SAMPLE = Class.forName("org.oneplus13.port.securityui.BatteryPageDisplay$Sample");
            READ = SAMPLE.getDeclaredMethod("read", String.class, String.class, String.class);
            READ.setAccessible(true);
        } catch (ReflectiveOperationException e) { throw new ExceptionInInitializerError(e); }
    }
    private static void node(Path root, String relative, String value) throws Exception {
        Path target = root.resolve(relative);
        Files.createDirectories(target.getParent());
        Files.write(target, value.getBytes(StandardCharsets.UTF_8));
    }
    private static Object read(Path root) throws Exception {
        return READ.invoke(null, root.resolve("battery").toString(),
            root.resolve("op").toString(), root.resolve("sub").toString());
    }
    private static Object value(Object sample, String name) throws Exception {
        Field field = SAMPLE.getDeclaredField(name);
        field.setAccessible(true);
        return field.get(sample);
    }
    private static void eq(Object sample, String name, Object expected) throws Exception {
        Object actual = value(sample, name);
        if (!java.util.Objects.equals(expected, actual))
            throw new AssertionError(name + ": expected " + expected + ", got " + actual);
        assertions++;
    }
    private static String bcc(String first, String current, String second) {
        String[] fields = new String[12];
        Arrays.fill(fields, "0");
        fields[6] = first; fields[8] = current; fields[11] = second;
        return String.join(",", fields);
    }
    public static void main(String[] args) throws Exception {
        Path base = Paths.get(args[0]).toAbsolutePath();
        Files.createDirectories(base);
        Path root = Files.createTempDirectory(base, "samples-");
        Path empty = root.resolve("empty");
        Object sample = read(empty);
        for (String field : new String[]{"temperature", "cycles", "design", "full", "voltage",
                "shutdown", "current", "remaining", "production", "firstUse", "power"}) eq(sample, field, null);

        Path low = root.resolve("low");
        node(low,"battery/current_now","50000");
        node(low,"battery/voltage_now","4100000");
        node(low,"battery/charge_now","50000");
        node(low,"battery/temp","0");
        node(low,"op/battery_cc","0");
        sample=read(low);
        eq(sample,"current",-50000L); eq(sample,"remaining",50L); eq(sample,"voltage",4100L);
        eq(sample,"temperature",0L); eq(sample,"cycles",0L); eq(sample,"power",null);
        node(low,"battery/current_now","-50000");
        sample=read(low); eq(sample,"current",50000L);
        node(low,"battery/current_now","0"); node(low,"battery/charge_now","0");
        sample=read(low); eq(sample,"current",0L); eq(sample,"remaining",0L);
        node(low,"battery/charge_now","-120000"); node(low,"sub/battery_rm","3500");
        sample=read(low); eq(sample,"remaining",3500L);

        Path negative = root.resolve("counter");
        node(negative,"battery/charge_counter","-1000000");
        node(negative,"sub/battery_fcc","5800"); node(negative,"battery/capacity","50");
        sample=read(negative); eq(sample,"remaining",null); eq(sample,"full",5800L);
        node(negative,"battery/charge_counter","1000000");
        sample=read(negative); eq(sample,"remaining",null);

        Path dual=root.resolve("dual");
        node(dual,"op/bcc_parms",bcc("4100","-1500","4200"));
        sample=read(dual); eq(sample,"voltage",4150L); eq(sample,"current",1500L); eq(sample,"power",12.45);
        node(dual,"op/bcc_parms",bcc("4100","1500","4200"));
        sample=read(dual); eq(sample,"current",-1500L); eq(sample,"power",-12.45);
        node(dual,"op/bcc_parms",bcc("4100","0","4200"));
        sample=read(dual); eq(sample,"current",0L); eq(sample,"power",0.0);
        node(dual,"op/bcc_parms",bcc("4100","1500","bad"));
        node(dual,"battery/voltage_now","4110000");
        sample=read(dual); eq(sample,"voltage",4110L); eq(sample,"power",null);
        node(dual,"op/bcc_parms","bad,short"); node(dual,"battery/current_now","-2000");
        sample=read(dual); eq(sample,"current",2000L); eq(sample,"power",null);
        node(dual,"battery/current_now","not-a-number");
        sample=read(dual); eq(sample,"current",null);

        // Actual OP13 raw mA node: no magnitude heuristic or API-unit reuse.
        Path op13=root.resolve("op13-current-contract");
        node(op13,"battery/current_now","1000");
        sample=read(op13); eq(sample,"current",-1000L); eq(sample,"power",null);
        node(op13,"battery/current_now","-1000");
        sample=read(op13); eq(sample,"current",1000L);
        node(op13,"battery/current_now","1");
        sample=read(op13); eq(sample,"current",-1L);
        node(op13,"battery/current_now","-1");
        sample=read(op13); eq(sample,"current",1L);
        node(op13,"battery/current_now","0");
        sample=read(op13); eq(sample,"current",0L);
        node(op13,"battery/current_now","1000");
        node(op13,"op/bcc_parms",bcc("4000","bad","4000"));
        sample=read(op13); eq(sample,"voltage",4000L); eq(sample,"current",-1000L); eq(sample,"power",-8.0);
        node(op13,"battery/current_now","-1000");
        sample=read(op13); eq(sample,"current",1000L); eq(sample,"power",8.0);
        node(op13,"battery/current_now","0");
        sample=read(op13); eq(sample,"current",0L); eq(sample,"power",0.0);
        // A valid BCC field remains authoritative over the fallback node.
        node(op13,"op/bcc_parms",bcc("4000","1500","4000"));
        sample=read(op13); eq(sample,"current",-1500L); eq(sample,"power",-12.0);
        node(op13,"op/bcc_parms",bcc("4000","bad","bad"));
        node(op13,"battery/current_now","1000");
        node(op13,"battery/voltage_now","4100000");
        sample=read(op13); eq(sample,"voltage",4100L); eq(sample,"current",-1000L); eq(sample,"power",null);

        Path bccFallback=root.resolve("bcc-validity-fallback");
        node(bccFallback,"battery/current_now","999");
        node(bccFallback,"op/bcc_parms","bad,short");
        node(bccFallback,"sub/bcc_parms",bcc("4000","1000","4200"));
        sample=read(bccFallback); eq(sample,"voltage",4100L); eq(sample,"current",-1000L); eq(sample,"power",-8.2);
        node(bccFallback,"op/bcc_parms",bcc("bad","bad","bad"));
        sample=read(bccFallback); eq(sample,"voltage",4100L); eq(sample,"current",-1000L); eq(sample,"power",-8.2);
        // Each usable OP field retains priority; only invalid fields use SUB.
        node(bccFallback,"op/bcc_parms",bcc("4100","bad","4200"));
        node(bccFallback,"sub/bcc_parms",bcc("4000","-1500","4000"));
        sample=read(bccFallback); eq(sample,"voltage",4150L); eq(sample,"current",1500L); eq(sample,"power",12.45);
        node(bccFallback,"op/bcc_parms",bcc("4100","0","bad"));
        sample=read(bccFallback); eq(sample,"voltage",4050L); eq(sample,"current",0L); eq(sample,"power",0.0);
        node(bccFallback,"op/bcc_parms",bcc("4100","1500","4200"));
        sample=read(bccFallback); eq(sample,"voltage",4150L); eq(sample,"current",-1500L); eq(sample,"power",-12.45);

        Path dates=root.resolve("dates");
        node(dates,"sub/battery_manu_date","00000000"); node(dates,"op/battery_manu_date","2026-01-15");
        node(dates,"sub/battery_first_usage_date","99999999");
        node(dates,"sub/design_capacity","6000"); node(dates,"sub/vbat_uv","3000");
        sample=read(dates); eq(sample,"production","2026-01-15"); eq(sample,"firstUse",null);
        eq(sample,"design",6000L); eq(sample,"shutdown",3000L);
        System.out.println("BatterySampleTest: " + assertions + " assertions passed");
    }
}
