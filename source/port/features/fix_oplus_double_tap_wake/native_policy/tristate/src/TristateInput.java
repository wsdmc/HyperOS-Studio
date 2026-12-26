package com.android.internal.tristate;

/** Input identity rules, independent of /dev/input/eventN and Android device IDs. */
public final class TristateInput {
    private TristateInput() {}

    public static boolean matchesName(String actual, String configured) {
        if (actual == null || configured == null || configured.isEmpty()) return false;
        if (actual.equals(configured)) return true;
        // Device-tree input names may carry a vendor prefix, e.g. oplus,hall_tri_state_key.
        int comma = actual.lastIndexOf(',');
        return comma >= 0 && actual.substring(comma + 1).equals(configured);
    }

    public static int position(String value) {
        if (value == null) return -1;
        String text = value.trim();
        if (text.length() != 1) return -1;
        char state = text.charAt(0);
        return state >= '1' && state <= '3' ? state - '0' : -1;
    }
}
