#!/usr/bin/env python3
"""Optional host test: execute the rebuilt DEX's tile loop + predicate on a JVM.

Pass one DEX (not an APK), make Ubuntu's enjarify module available on PYTHONPATH,
and provide javac/java on PATH. Does not use a device or install an APK.
"""
import argparse
import subprocess
import tempfile
from pathlib import Path

from enjarify import parsedex
from enjarify.jvm import writeclass
from enjarify.jvm.optimization import options


STUBS = {
    'android/os/Bundle': 'public class Bundle {}',
    'android/os/UserHandle': 'public class UserHandle { public int getIdentifier() { return 17; } }',
    'android/content/ComponentName': 'public class ComponentName {}',
    'android/content/Intent': '''public class Intent {
        public String action, pkg;
        public ComponentName component;
        public Intent selector;
        public Intent() {}
        public String getAction() { return action; }
        public String getPackage() { return pkg; }
        public ComponentName getComponent() { return component; }
        public Intent getSelector() { return selector; }
    }''',
    'android/content/Context': '''public class Context {
        public android.content.pm.PackageManager pm = new android.content.pm.PackageManager();
        public android.content.pm.PackageManager getPackageManager() { return pm; }
    }''',
    'android/content/pm/PackageItemInfo': '''public class PackageItemInfo {
        public String packageName, name; public android.os.Bundle metaData;
    }''',
    'android/content/pm/ComponentInfo': 'public class ComponentInfo extends PackageItemInfo {}',
    'android/content/pm/ActivityInfo': 'public class ActivityInfo extends ComponentInfo {}',
    'android/content/pm/ResolveInfo': '''public class ResolveInfo {
        public boolean system; public ActivityInfo activityInfo;
    }''',
    'android/content/pm/PackageManager': '''public class PackageManager {
        public java.util.List<ResolveInfo> items;
        public int queries;
        public android.content.Intent got;
        public java.util.List<ResolveInfo> queryIntentActivitiesAsUser(android.content.Intent i, int flags, int user) {
            if (flags != 128 || user != 17) throw new AssertionError("flags or user changed");
            queries++; got = i; return items;
        }
    }''',
    'com/android/settingslib/drawer/ProbeSink': '''public class ProbeSink {
        public static void loadTile(android.os.UserHandle u, java.util.Map m, String cat,
                java.util.List out, android.content.Intent i, android.os.Bundle b,
                android.content.pm.ComponentInfo c) {
            if (b == null || b != c.metaData || m == null || !"test".equals(cat) || u == null)
                throw new AssertionError("forwarded argument mismatch");
            out.add(c);
        }
    }''',
}

RUNNER = '''import android.content.*;
import android.content.pm.*;
import android.os.*;
import java.util.*;
import java.lang.reflect.*;
public class Runner {
    static final String ACTION = "com.android.settings.MANUFACTURER_APPLICATION_SETTING";
    static final String WARRANTY = "com.nearme.basewallet.SysSettingWarrantyActivity";
    static ResolveInfo item(String pkg, String name, boolean system) {
        ResolveInfo r = new ResolveInfo(); r.system = system; r.activityInfo = new ActivityInfo();
        r.activityInfo.packageName = pkg; r.activityInfo.name = name; r.activityInfo.metaData = new Bundle(); return r;
    }
    public static void main(String[] args) throws Exception {
        Class<?> t = Class.forName("com.android.settingslib.drawer.TileUtils");
        Method loop = t.getDeclaredMethod("loadActivityTiles", Context.class, UserHandle.class,
                Map.class, String.class, List.class, Intent.class);
        Method skip = t.getDeclaredMethod("op13SkipManufacturerActivity", Intent.class, ActivityInfo.class);
        loop.setAccessible(true); skip.setAccessible(true);
        List<ResolveInfo> rows = new ArrayList<>(Arrays.asList(
            item("other", "Before", true), item("com.finshell.wallet","A",true),
            item("com.oneplus.gallery","B",true), item("com.heytap.tas",WARRANTY,true),
            item("com.heytap.tas","Other",true), item("other",WARRANTY,true),
            item("com.finshell.walletx","AlmostWallet",true), item("com.heytap.tas",null,true),
            item(null, null, true), item("third.party","NotSystem",false),
            item("com.oneplus.gallery","NotSystem",false), item("other", "After",true)));
        rows.add(rows.get(0)); rows.add(rows.get(1));
        List<ResolveInfo> query = Collections.unmodifiableList(rows);
        List<ResolveInfo> before = new ArrayList<>(query);
        String[] actions = {ACTION, "com.android.settings.action.EXTRA_SETTINGS",
                "com.android.settings.OPERATOR_APPLICATION_SETTING", null};
        int combinations=0, nullChecks=0;
        for (String action: actions) for (int scope=0;scope<8;scope++) {
            Intent i=new Intent(); i.action=action;
            if ((scope & 1)!=0) i.pkg = "com.finshell.wallet";
            if ((scope & 2)!=0) i.component = new ComponentName();
            if ((scope & 4)!=0) i.selector = new Intent();
            List<ActivityInfo> expected = new ArrayList<>();
            for (int n=0;n<rows.size();n++)
                if (rows.get(n).system && !(scope==0 && ACTION.equals(action) &&
                      (n==1 || n==2 || n==3 || n==13))) expected.add(rows.get(n).activityInfo);
            Context c=new Context(); c.pm.items=query;
            List<ActivityInfo> got=new ArrayList<>();
            loop.invoke(null, c, new UserHandle(), new HashMap<Object,Object>(), "test", got, i);
            if (!got.equals(expected) || c.pm.queries!=1 || c.pm.got!=i || !query.equals(before))
                throw new AssertionError("wrong rows, order or query: "+action+" scopes="+scope);
            if ((Boolean)skip.invoke(null,i,null)) throw new AssertionError("null activity");
            nullChecks++; combinations++;
        }
        for(ResolveInfo r:rows){if((Boolean)skip.invoke(null,null,r.activityInfo)) throw new AssertionError("null intent"); nullChecks++;}
        System.out.printf("%d query combinations x %d ordered rows; %d null-input checks passed%n",
            combinations,rows.size(),nullChecks);
    }
}'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dex', type=Path)
    args = parser.parse_args()
    dx = parsedex.DexFile(args.dex.read_bytes())
    name = b'com/android/settingslib/drawer/TileUtils'
    cls, = [c for c in dx.classes if c.name == name]
    cls.parseData()
    # Translate only the two tested methods, directly from the assembled DEX;
    # redirect their single external effect (the downstream tile consumer) to a recorder.
    keep = {b'loadActivityTiles', b'op13SkipManufacturerActivity'}
    cls.data.methods = [m for m in cls.data.methods if m.id.name in keep]
    assert {m.id.name for m in cls.data.methods} == keep
    old = dx.method_id
    sink_uses = []

    def method_id(index):
        m = old(index)
        if m.cname == name and m.name == b'loadTile':
            sink_uses.append(index)
            m.cname = b'com/android/settingslib/drawer/ProbeSink'
        return m

    dx.method_id = method_id
    data = writeclass.toClassFile(cls, options.NONE)
    assert len(set(sink_uses)) == 1
    with tempfile.TemporaryDirectory(prefix='native-ui-settings-probe-') as td:
        root = Path(td)
        dest = root / (name.decode() + '.class')
        dest.parent.mkdir(parents=True)
        dest.write_bytes(data)
        paths = []
        for key, body in STUBS.items():
            path = root / (key + '.java')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('package ' + key.rsplit('/', 1)[0].replace('/', '.') + ';\n' + body)
            paths.append(str(path))
        runner = root / 'Runner.java'
        runner.write_text(RUNNER)
        subprocess.run(['javac', '-encoding', 'UTF-8', '-d', td, *paths, str(runner)], check=True)
        subprocess.run(['java', '-Dfile.encoding=UTF-8', '-Xverify:all', '-cp', td, 'Runner'], check=True)


if __name__ == '__main__':
    main()
