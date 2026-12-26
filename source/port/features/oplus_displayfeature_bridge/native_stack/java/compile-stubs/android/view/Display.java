package android.view;

/** Compiler declarations only. Never included in the generated helper DEX.
 * getUniqueId is checked against the current ROM's framework.jar before use.
 */
public final class Display {
    public static final int DEFAULT_DISPLAY = 0;
    public static final int STATE_OFF = 1;
    public static final int STATE_ON = 2;
    public static final int STATE_DOZE = 3;
    public static final int STATE_DOZE_SUSPEND = 4;
    private Display() {}
    public native int getState();
    public native String getUniqueId();
}
