package research.cwb;

import java.util.Set;

public final class CwbObservationTest {
    private static int checks;
    private static void equal(long expected, long actual) {
        checks++;
        if (expected != actual) throw new AssertionError(expected + " != " + actual);
    }
    public static void main(String[] args) {
        equal(4630946756802996883L, CwbDisplayIdentity.fromUniqueId("local:4630946756802996883"));
        equal(4630946983774026899L, CwbDisplayIdentity.fromUniqueId("local:4630946983774026899"));
        equal(123, CwbDisplayIdentity.fromUniqueId("local:123")); // Native retains its independent whitelist.
        equal(-1, CwbDisplayIdentity.fromUniqueId("local:18446744073709551615"));
        for (String invalid : new String[] {null, "", "local:", "local:0", "local:01", "local:-1",
                "local:+1", "local: 1", "local:1 ", " local:1", "LOCAL:1", "virtual:4630946756802996883",
                "local:1:2", "local:1\n", "local:１", "local:18446744073709551616", "local:999999999999999999999"})
            equal(0, CwbDisplayIdentity.fromUniqueId(invalid));
        CwbTorchState torch = new CwbTorchState();
        equal(-1, torch.clear());
        torch.replace(Set.of("0", "2")); equal(-1, torch.clear());
        torch.changed("0", false); equal(-1, torch.clear());
        torch.changed("2", false); equal(1, torch.clear());
        torch.changed("0", true); equal(0, torch.clear());
        torch.unavailable("2"); equal(0, torch.clear());
        torch.changed("0", false); equal(-1, torch.clear());
        torch.changed("2", false); equal(1, torch.clear());
        torch.changed("4", false); equal(-1, torch.clear());
        torch.replace(Set.of("0", "2", "4")); equal(-1, torch.clear());
        for (String id : Set.of("0", "2", "4")) torch.changed(id, false);
        equal(1, torch.clear());
        torch.invalidate(); equal(-1, torch.clear());
        torch.changed("0", false); equal(-1, torch.clear());
        torch.replace(Set.of("0")); equal(-1, torch.clear());
        torch.changed("0", false); equal(1, torch.clear());
        System.out.println("CWB display identity and torch recovery: " + checks + " checks passed");
    }
}
