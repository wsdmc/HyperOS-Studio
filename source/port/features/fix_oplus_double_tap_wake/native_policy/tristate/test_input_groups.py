"""Check native hardware membership and typed reflection without Android writes."""
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SOURCES = {
    'com/android/server/LocalServices.java': '''package com.android.server;
public final class LocalServices {
 public static Object service;
 public static Object getService(Class<?> type) { return service; }
}
''',
    'com/android/server/input/InputManagerInternal.java': '''package com.android.server.input;
public abstract class InputManagerInternal {}
''',
    'com/android/server/input/NativeInputManagerService.java': '''package com.android.server.input;
public interface NativeInputManagerService { String dump(); }
''',
    'com/android/server/input/InputManagerService.java': '''package com.android.server.input;
public final class InputManagerService {
 private final NativeInputManagerService renamedNative;
 private static NativeInputManagerService ignoredStatic;
 public InputManagerService(NativeInputManagerService nativeService) { renamedNative = nativeService; }
 public final class RenamedLocal extends InputManagerInternal {}
 public static class ParentLocal extends InputManagerInternal {
  private final InputManagerService renamedOwner;
  private static InputManagerService ignoredOwner;
  public ParentLocal(InputManagerService value) { renamedOwner = value; }
 }
 public static final class InheritedLocal extends ParentLocal {
  public InheritedLocal(InputManagerService value) { super(value); }
 }
 public static final class AmbiguousLocal extends ParentLocal {
  private final InputManagerService secondOwner;
  public AmbiguousLocal(InputManagerService value) { super(value); secondOwner = value; }
 }
}
''',
    'InputGroupsTest.java': r'''import com.android.internal.tristate.TristateInputGroups;
import com.android.server.LocalServices;
import com.android.server.input.InputManagerInternal;
import com.android.server.input.InputManagerService;
import com.android.server.input.NativeInputManagerService;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

public final class InputGroupsTest {
 private static final String NAME = "hall_tri_state_key";
 private static int checks;
 private static String hub(int id, String name) {
  return "    " + id + ": " + name + "\n      Classes: KEYBOARD\n";
 }
 private static String reader(int id, String name, String members) {
  return "  Device " + id + ": " + name + "\n    EventHub Devices: [ " + members + " ] \n"
      + "    Generation: 69\n    Keyboard Input Mapper:\n      KeyDowns: 0 keys currently down\n";
 }
 private static String dump(String hardware, String logical) {
  return "Input Manager State:\n  Unrelated: true\n\nEvent Hub State:\n  BuiltInKeyboardId: -2\n"
      + "  Devices:\n" + hardware + "  Unattached video devices:\n    <none>\n\n"
      + "Input Reader State (Nums of device: 9):\n" + logical
      + "  Configuration:\n    ExcludedDeviceNames: []\n\nInput Dispatcher State:\n";
 }
 private static void expect(String value, Integer... ids) {
  Set<Integer> actual = TristateInputGroups.parse(value, NAME);
  Set<Integer> expected = new HashSet<Integer>(Arrays.asList(ids));
  if (!actual.equals(expected)) throw new AssertionError(actual + " != " + expected);
  try { actual.add(999); throw new AssertionError("mutable result"); }
  catch (UnsupportedOperationException correct) { }
  checks++;
 }
 private static void malformed(String value) {
  try { TristateInputGroups.parse(value, NAME); throw new AssertionError("accepted malformed input"); }
  catch (IllegalArgumentException correct) { checks++; }
 }
 private static void failedDiscovery() {
  try { TristateInputGroups.discover(NAME); throw new AssertionError("silently accepted missing service"); }
  catch (ReflectiveOperationException correct) { checks++; }
 }
 public static void main(String[] args) throws Exception {
  String hardware = hub(5, "oplus,hall_tri_state_key") + hub(8, "oplus_fp_input")
      + hub(1, "USB F3 keyboard") + hub(-1, "Virtual");
  String grouped = dump(hardware, reader(5, "oplus_fp_input", "8 5")
      + "    Keyboard Input Mapper:\n      KeyDowns: 0 keys currently down\n"
      + reader(8, "USB F3 keyboard", "1") + reader(-1, "Virtual", "-1"));
  expect(grouped, 5); // Startup can occur after the hardware was merged.
  expect(dump(hardware, reader(5, NAME, "5") + reader(6, "oplus_fp_input", "8")), 5);
  expect(dump(hardware, reader(5, "oplus_fp_input", "8 5")), 5); // Logical rename keeps membership.
  expect(dump(hub(37, "oneplus," + NAME) + hub(2, "fingerprint"), reader(19, "fingerprint", "2 37")), 19);
  expect(dump(hardware, reader(5, "oplus_fp_input", "8") + reader(8, "USB F3 keyboard", "1")));
  expect(dump(hub(8, "USB F3 keyboard"), reader(5, NAME, "8"))); // Logical name alone is not proof.
  expect(dump(hub(5, NAME + "_backup"), reader(5, NAME, "5")));
  expect(dump(hub(5, NAME), reader(7, "merged", "5")).replace("Input Reader State (Nums of device: 9):", "Input Reader State:"), 7);
  expect(grouped.replace("\n", "\r\n"), 5);
  expect(dump("", ""));
  expect(dump(hub(1, "USB keyboard"), reader(3, "USB keyboard", "1"))
      + hub(5, NAME) + reader(5, NAME, "5")); // Ignore lookalike records outside native sections.
  malformed(null);
  malformed("");
  malformed(new String(new char[TristateInputGroups.MAX_DUMP_CHARS + 1]));
  malformed(grouped.replace("Event Hub State:", "Other State:"));
  malformed(grouped.replace("Input Reader State (Nums of device: 9):", "Other Reader State:"));
  malformed(dump(hardware, "  Device 5: oplus_fp_input\n"));
  malformed(dump(hardware, "    EventHub Devices: [ 5 ]\n"));
  malformed(dump(hardware, reader(5, "merged", "5 91"))); // Missing physical member fails closed.
  malformed(dump(hardware, reader(5, "merged", "5 5")));
  malformed(dump(hardware, reader(5, "merged", "5 garbage")));
  malformed(dump(hardware, reader(5, "merged", "5,8")));
  malformed(dump(hardware, reader(5, "merged", "")));
  malformed(dump(hardware, reader(5, "merged", "999999999999999999999")));
  malformed(dump(hardware, reader(5, "merged", "5")).replace("[ 5 ]", "[ 5 "));
  malformed(dump(hardware, reader(5, "merged", "5") + reader(5, "again", "8")));
  malformed(dump(hardware + hub(5, "duplicate"), reader(5, "merged", "5")));
  malformed(dump(hardware, reader(5, "merged", "5") + "    EventHub Devices: [ 8 ]\n"));
  malformed(dump(hardware, reader(5, "merged", "5")) + "Event Hub State:\n");
  malformed(dump(hub(5, NAME + "\t"), reader(5, "merged", "5")));
  malformed(dump(hardware, reader(5, "merged", "5")).replace("  Device 5:", "  Device bad:"));
  try { TristateInputGroups.parse(grouped, ""); throw new AssertionError(); }
  catch (IllegalArgumentException correct) { checks++; }

  final String nativeDump = grouped;
  InputManagerService service = new InputManagerService(new NativeInputManagerService() {
   public String dump() { return nativeDump; }
  });
  LocalServices.service = service.new RenamedLocal();
  if (!TristateInputGroups.discover(NAME).equals(new HashSet<Integer>(Arrays.asList(5))))
   throw new AssertionError("typed outer-instance discovery failed");
  checks++;
  LocalServices.service = new InputManagerService.InheritedLocal(service);
  if (!TristateInputGroups.discover(NAME).contains(5)) throw new AssertionError("inherited typed field failed");
  checks++;
  LocalServices.service = new InputManagerService.AmbiguousLocal(service);
  failedDiscovery();
  LocalServices.service = new InputManagerInternal() {};
  failedDiscovery();
  LocalServices.service = null;
  failedDiscovery();
  LocalServices.service = new InputManagerService.InheritedLocal(new InputManagerService(null));
  failedDiscovery();
  LocalServices.service = new InputManagerService.InheritedLocal(new InputManagerService(new NativeInputManagerService() {
   public String dump() { throw new IllegalStateException("native dump failure"); }
  }));
  failedDiscovery();
  for (String path : args) {
   String live = new String(Files.readAllBytes(Paths.get(path)), StandardCharsets.UTF_8);
   expect(live, 5);
  }
  System.out.println("Native input membership, immutable snapshots and typed reflection: " + checks + " checks passed");
 }
}
''',
}


with tempfile.TemporaryDirectory(prefix='tristate-input-groups-test-') as temporary:
    root = Path(temporary)
    for relative, text in SOURCES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    sources = [HERE / 'src/TristateInput.java', HERE / 'src/TristateInputGroups.java']
    sources.extend(root / relative for relative in SOURCES)
    subprocess.run(['javac', '--release', '8', '-d', str(root), *map(str, sources)], check=True)
    fixtures = []
    for index, argument in enumerate(sys.argv[1:]):
        data = Path(argument).read_bytes()
        encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        fixture = root / f'captured-input-{index}.txt'
        fixture.write_text(data.decode(encoding), encoding='utf-8')
        fixtures.append(str(fixture))
    subprocess.run(['java', '-cp', str(root), 'InputGroupsTest', *fixtures], check=True)
