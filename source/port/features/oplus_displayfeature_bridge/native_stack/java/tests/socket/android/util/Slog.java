package android.util;import java.util.*;
public final class Slog {public static final List<String> lines=new ArrayList<>();public static int i(String t,String m){lines.add(t+":"+m);return 0;}}
