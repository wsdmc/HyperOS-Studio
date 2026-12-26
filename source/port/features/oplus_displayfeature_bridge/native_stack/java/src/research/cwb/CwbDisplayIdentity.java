package research.cwb;

/** Physical identity from the same default Display that supplied its state.
 * LocalDisplayAdapter uses local:<unsigned physical display id>. Native code
 * independently checks the board/panel and its supported physical IDs.
 */
final class CwbDisplayIdentity {
    private CwbDisplayIdentity() {}
    static long fromUniqueId(String uniqueId) {
        if (uniqueId == null || !uniqueId.startsWith("local:")) return 0;
        String value = uniqueId.substring(6);
        if (value.isEmpty() || value.length() > 20 || value.charAt(0) == '0') return 0;
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c < '0' || c > '9') return 0;
        }
        try { return Long.parseUnsignedLong(value); }
        catch (NumberFormatException error) { return 0; }
    }
}
