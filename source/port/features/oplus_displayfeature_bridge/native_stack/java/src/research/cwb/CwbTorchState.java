package research.cwb;

import java.util.HashMap;
import java.util.Map;
import java.util.Set;

/** Handler-confined inventory. A new inventory needs fresh callback states. */
final class CwbTorchState {
    private final Map<String, Integer> states = new HashMap<>();
    private boolean valid;
    void invalidate() { valid = false; }
    boolean valid() { return valid; }
    void replace(Set<String> flashCameras) {
        states.clear();
        for (String id : flashCameras) states.put(id, -1);
        valid = true;
    }
    void changed(String id, boolean enabled) {
        if (!states.containsKey(id)) valid = false;
        states.put(id, enabled ? 0 : 1);
    }
    void unavailable(String id) {
        if (states.containsKey(id)) states.put(id, -1);
    }
    int clear() {
        if (!valid) return -1;
        int clear = 1;
        for (int state : states.values()) {
            if (state == 0) return 0;
            if (state == -1) clear = -1;
        }
        return clear;
    }
}
