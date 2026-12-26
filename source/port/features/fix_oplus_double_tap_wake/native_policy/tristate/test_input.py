"""Exercise physical input identity without Android or a fixed event number."""
from pathlib import Path
import subprocess
import tempfile

source = Path(__file__).resolve().parent / 'src/TristateInput.java'
with tempfile.TemporaryDirectory(prefix='tristate-input-test-') as tmp:
    root = Path(tmp)
    test = root / 'InputTest.java'
    test.write_text('''import com.android.internal.tristate.TristateInput;
public final class InputTest {
 static void require(boolean value) { if (!value) throw new AssertionError(); }
 public static void main(String[] args) {
  String configured = "hall_tri_state_key";
  require(TristateInput.matchesName("hall_tri_state_key", configured));
  require(TristateInput.matchesName("oplus,hall_tri_state_key", configured));
  require(TristateInput.matchesName("oneplus,hall_tri_state_key", configured));
  require(!TristateInput.matchesName("USB keyboard", configured));
  require(!TristateInput.matchesName("hall_tri_state_key_backup", configured));
  require(!TristateInput.matchesName("fakehall_tri_state_key", configured));
  require(!TristateInput.matchesName(null, configured));
  require(!TristateInput.matchesName(configured, ""));
  for (int position = 1; position <= 3; position++)
   require(TristateInput.position(" " + position + "\\n") == position);
  for (String value : new String[]{null, "", "0", "4", "11", "1 2", "error"})
   require(TristateInput.position(value) == -1);
  System.out.println("Slider vendor-prefix identity and driver-state parsing: passed");
 }
}
''')
    subprocess.run(['javac', '--release', '8', '-d', str(root), str(source), str(test)], check=True)
    subprocess.run(['java', '-cp', str(root), 'InputTest'], check=True)
