from pathlib import Path
import sys,re
project=Path(sys.argv[1])
for part in ('vendor','odm'):
 for file in (project/part/'etc/init').glob('*.rc'):
  text=file.read_text()
  if 'interface aidl vendor.xiaomi.hardware.micharge.IMiCharge/default' in text and file.name!='vendor.oplus.micharge-bridge.rc':
   raise SystemExit('Existing MiCharge service requires migration before install: '+str(file))
policy=(project/'vendor/etc/selinux/vendor_sepolicy.cil').read_text()
for name in ('hal_micharge_default','hal_micharge_default_exec','hal_charger_oplus','hal_charger_service'):
 if '(type '+name+')' not in policy:raise SystemExit('Missing policy type '+name)
