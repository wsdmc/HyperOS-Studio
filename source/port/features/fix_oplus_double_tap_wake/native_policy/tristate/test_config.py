"""Run Android-independent configuration policy with the real compiled source."""
from pathlib import Path
import subprocess
import tempfile

source = Path(__file__).resolve().parent / 'src/TristateConfig.java'
with tempfile.TemporaryDirectory(prefix='tristate-config-test-') as tmp:
    root = Path(tmp)
    test = root / 'ConfigTest.java'
    test.write_text('''import com.android.internal.tristate.TristateConfig;
public final class ConfigTest {
 static void require(boolean test) { if (!test) throw new AssertionError(); }
 public static void main(String[] args) {
  String[] defaults = {"silent", "vibrate", "ring"};
  for (int i=1; i<=3; i++) {
   require(defaults[i-1].equals(TristateConfig.value(null,i)));
   require("none".equals(TristateConfig.value("removed_action",i)));
   require("none".equals(TristateConfig.value("none",i)));
  }
  for (String action : new String[]{"mute","zen_mode","turn_on_torch","launch_peep_protection","silent","vibrate","ring","none"})
   require(!TristateConfig.requiresUnlock(action));
  for (String action : new String[]{"launch_ai_memory","launch_voice_note","screen_shot","launch_screen_recorder","launch_camera"})
   require(TristateConfig.requiresUnlock(action));
  require(TristateConfig.ringer("silent")==0 && TristateConfig.ringer("vibrate")==1 && TristateConfig.ringer("ring")==2);
  require(TristateConfig.ringer("mute")==-1 && TristateConfig.ringer("none")==-1);
  require(TristateConfig.ACTIONS.length==TristateConfig.CHINESE.length && TristateConfig.ACTIONS.length==TristateConfig.ENGLISH.length);
  for (String action : new String[]{"launch_ai_memory","mute","zen_mode","launch_peep_protection","launch_voice_note","launch_voice_assistant","none"})
   require(action.equals(TristateConfig.ACTIONS[TristateConfig.index(action)]));
  System.out.println("Defaults, removed actions, none, lockscreen action policy and stock presets: passed");
 }
}
''')
    subprocess.run(['javac', '-encoding', 'UTF-8', '--release', '8', '-d', str(root), str(source), str(test)], check=True)
    subprocess.run(['java', '-Dfile.encoding=UTF-8', '-cp', str(root), 'ConfigTest'], check=True)
