"""Negative match tests using isolated minimal copies of actual patched methods."""
from pathlib import Path
import unittest,tempfile,sys,shutil,json,os
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT))
from patch import patch,choose,candidates,descriptor
from native_smali import METHOD
FIRST=Path(os.environ.get('COS_WALLET_TEST_BUILD',ROOT/'candidates-first'))
class Rejections(unittest.TestCase):
 def run_case(self,name,mutation):
  item=next(x for x in json.loads((FIRST/'manifest.json').read_text())['inputs'] if x['name']==name)
  with tempfile.TemporaryDirectory(prefix='wallet-test-',dir=ROOT) as tmp:
   session=Path(tmp);decoded=session/'decoded';decoded.mkdir()
   for anchor in item['anchors']:
    rel=anchor['class'][1:-1]+'.smali';source=next((FIRST/name/'session/decoded').glob('smali*/'+rel));dst=decoded/'smali'/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,dst)
   if name=='Settings':
    rel='com/android/settings/nfc/DefaultPaymentSettings.smali';src=next((FIRST/name/'session/decoded').glob('smali*/'+rel));dst=decoded/'smali'/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dst)
   if name=='SecureElement':
    rel='com/android/se/security/ChannelAccess.smali';src=next((FIRST/name/'session/decoded').glob('smali*/'+rel));dst=decoded/'smali'/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dst)
   mutation(decoded)
   with self.assertRaises(RuntimeError):patch(name,session,FIRST/('helpers-'+name)/'decoded',session/'report')
 def test_se_duplicate(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/se/security/AccessControlEnforcer.smali'));q=d/'smali/renamed/Other.smali';q.parent.mkdir();q.write_text(p.read_text().replace('Lcom/android/se/security/AccessControlEnforcer;','Lrenamed/Other;'))
  self.run_case('SecureElement',mutate)
 def test_tsm_duplicate(self):
  def mutate(d):
   p=next(d.glob('smali*/com/miui/tsmclient/service/NfcEventMonitorService.smali'));q=d/'smali/Other.smali';q.write_text(p.read_text().replace('Lcom/miui/tsmclient/service/NfcEventMonitorService;','LOther;'))
  self.run_case('MITSMClient',mutate)
 def test_ams_tampered_call(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/server/am/ActivityManagerService.smali'));p.write_text(p.read_text().replace('invoke-static/range {p0 .. p0}, Llocal/mio/wallet/system/RuntimePermissions;','invoke-static/range {p1 .. p1}, Llocal/mio/wallet/system/RuntimePermissions;'))
  self.run_case('services',mutate)
 def test_framework_tampered_branch(self):
  def mutate(d):
   p=next(d.glob('smali*/android/os/ServiceManager.smali'));p.write_text(p.read_text().replace('if-eqz v0, :cos_wallet_eid_continue','if-nez v0, :cos_wallet_eid_continue'))
  self.run_case('framework',mutate)
 def test_settings_unknown_layout(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/settings/SettingsActivity.smali'));p.write_text(p.read_text().replace('Switching to fragment ','changed runtime layout '))
  self.run_case('Settings',mutate)
 def test_miui_duplicate(self):
  def mutate(d):
   p=next(d.glob('smali*/com/miui/server/input/util/ShortCutActionsUtils.smali'));q=d/'smali/Other.smali';q.write_text(p.read_text().replace('Lcom/miui/server/input/util/ShortCutActionsUtils;','LOther;'))
  self.run_case('miui-services',mutate)
 def test_systemui_tampered_branch(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/systemui/wallet/controller/QuickAccessWalletController.smali'));p.write_text(p.read_text().replace('if-eqz v0, :cos_wallet_gesture_continue','if-nez v0, :cos_wallet_gesture_continue'))
  self.run_case('SystemUI',mutate)
 def test_se_wrong_package_operand(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/se/security/AccessControlEnforcer.smali'));p.write_text(p.read_text().replace('invoke-static {v0, p2}, Llocal/mio/wallet/system/WalletSigners;','invoke-static {v0, p1}, Llocal/mio/wallet/system/WalletSigners;'))
  self.run_case('SecureElement',mutate)
 def test_se_wrong_pm_operand(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/se/security/AccessControlEnforcer.smali'));p.write_text(p.read_text().replace('iget-object v0, p0, Lcom/android/se/security/AccessControlEnforcer;->mPackageManager:','iget-object v1, p0, Lcom/android/se/security/AccessControlEnforcer;->mPackageManager:',1))
  self.run_case('SecureElement',mutate)
 def test_miui_moved_gate(self):
  def mutate(d):
   p=next(d.glob('smali*/com/miui/server/input/util/ShortCutActionsUtils.smali'));t=p.read_text();start=t.index('    invoke-static {v2}, Llocal/mio/wallet/system/WalletGesture;');end=t.index('    :cos_wallet_qaw_continue',start)+len('    :cos_wallet_qaw_continue\n');block=t[start:end];t=t[:start]+t[end:];at=t.index('    .locals 5',t.index('.method private launchDefaultWallet'))+len('    .locals 5\n');p.write_text(t[:at]+block+t[at:])
  self.run_case('miui-services',mutate)
 def test_comment_anchor_rejected(self):
  def mutate(d):
   p=next(d.glob('smali*/com/android/settings/SettingsActivity.smali'));t=p.read_text().replace('"Switching to fragment "','"changed layout " # "Switching to fragment "');p.write_text(t)
  self.run_case('Settings',mutate)
 def test_helper_tamper_rejected(self):
  def mutate(d):
   src=next((FIRST/'helpers-MITSMClient/decoded').glob('smali*/local/mio/wallet/system/TsmBridge.smali'));dst=d/'smali/local/mio/wallet/system/TsmBridge.smali';dst.parent.mkdir(parents=True);dst.write_text(src.read_text().replace('com.miui.nfc.action.RF_ON','com.miui.nfc.action.RF_CHANGED'))
  self.run_case('MITSMClient',mutate)
if __name__=='__main__':unittest.main()
