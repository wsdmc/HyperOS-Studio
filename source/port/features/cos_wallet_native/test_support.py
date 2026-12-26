"""Metadata migration safety contracts; no production writes."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from support import metadata_paths,prepared_tree,install,safe,module,stale_artifacts,remove_stale

PORT=Path(os.environ.get('WALLET_TEST_PORT',str(Path(__file__).resolve().parents[2])))

class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='wallet-metadata-')
        self.root=Path(self.tmp.name)
        self.source=self.root/'source';self.source.mkdir()
        self.project=self.root/'project';self.project.mkdir()
        for p in [self.source,self.project]:
            (p/'config').mkdir()
        self.a=self.source/'my_preload/system/app/TasWallet';self.a.mkdir(parents=True)
        (self.a/'TasWallet.apk').write_bytes(b'input-apk')
        (self.source/'config/my_preload_file_contexts').write_text('/my_preload/system/app/TasWallet u:object_r:system_file:s0\n/my_preload/system/app/TasWallet/TasWallet\\.apk u:object_r:system_file:s0\n')
        (self.source/'config/my_preload_fs_config').write_text('my_preload/system/app/TasWallet 0 0 0755\nmy_preload/system/app/TasWallet/TasWallet.apk 0 0 0644\n')
        for part in ('system','system_ext','product','vendor','odm'):
            (self.project/part).mkdir()
            prefixes=['system/system','system/system/priv-app'] if part=='system' else []
            for prefix in prefixes:(self.project/prefix).mkdir(exist_ok=True)
            (self.project/'config'/f'{part}_file_contexts').write_text('# keep\n'+''.join('/'+x+' u:object_r:system_file:s0\n' for x in prefixes))
            (self.project/'config'/f'{part}_fs_config').write_text(''.join(x+' 0 0 0755\n' for x in prefixes))
    def tearDown(self):self.tmp.cleanup()
    def rows(self):return prepared_tree(PORT,self.source,'my_preload/system/app/TasWallet','system/system/priv-app/TasWallet')
    def test_profile_priority_and_names(self):
        self.assertEqual(metadata_paths(PORT,self.source,('my_preload',))['my_preload'][0].name,'my_preload_file_contexts')
        d=self.source/'DNA_config';d.mkdir()
        for suffix in ['contexts','fsconfig']:(d/f'my_preload_{suffix}.txt').write_text('')
        self.assertEqual(metadata_paths(PORT,self.source,('my_preload',))['my_preload'][0].parent,d)
    def test_missing_source_metadata_rejected_before_write(self):
        (self.source/'config/my_preload_fs_config').write_text('')
        with self.assertRaisesRegex(ValueError,'paired metadata'):self.rows()
        self.assertFalse((self.project/'system/system/priv-app/TasWallet').exists())
    def test_escaped_contexts_and_repeat_install(self):
        rows=self.rows();self.assertIn('TasWallet\\.apk',rows[1]['contexts'])
        p=self.project/'config/system_file_contexts';p.chmod(0o640)
        first=install(PORT,self.project,rows,self.root/'record1',True)
        second=install(PORT,self.project,rows,self.root/'record2',True)
        self.assertEqual(len(first['changed_paths']),1);self.assertEqual(second['changed_paths'],[])
        if os.name!='nt':self.assertEqual(p.stat().st_mode&0o777,0o640)
        self.assertIn('# keep',p.read_text())
    def test_symlink_rejected(self):
        (self.project/'system/system/priv-app/TasWallet').symlink_to(self.a)
        with self.assertRaisesRegex(ValueError,'Symlink'):install(PORT,self.project,self.rows(),self.root/'record',True)
    def test_destination_conflict_preflight(self):
        dest=self.project/'system/system/priv-app/TasWallet';dest.mkdir()
        with self.assertRaisesRegex(ValueError,'lacks metadata'):install(PORT,self.project,self.rows(),self.root/'record',True)
        self.assertFalse((dest/'TasWallet.apk').exists())
    def test_nonfinal_and_outer_system_rejected(self):
        rows=self.rows();rows[0]['path']='system/app/Bad'
        with self.assertRaisesRegex(ValueError,'inner system'):install(PORT,self.project,rows,self.root/'record')
    def test_duplicate_target_rejected(self):
        rows=self.rows()
        with self.assertRaisesRegex(ValueError,'Duplicate'):install(PORT,self.project,rows+rows,self.root/'record')
    def test_regular_file_ancestor_preflight(self):
        (self.project/'system/system/priv-app/Bad').write_bytes(b'x')
        with self.assertRaisesRegex(ValueError,'Non-directory ancestor'):safe(self.project,'system/system/priv-app/Bad/sub/file')
    def test_invalid_generated_uid_preflight(self):
        rows=self.rows();rows[-1]['fsconfig']=rows[-1]['path']+' invalid 0 0644'
        with self.assertRaisesRegex(ValueError,'ownership/mode'):install(PORT,self.project,rows,self.root/'record',True)
        self.assertFalse((self.project/'system/system/priv-app/TasWallet').exists())
    def test_explicit_directory_metadata_precedence(self):
        rows=self.rows();rows[0]['fsconfig']=rows[0]['path']+' 0 0 0700'
        install(PORT,self.project,rows,self.root/'record',True)
        content=(self.project/'config/system_fs_config').read_text()
        self.assertIn(rows[0]['fsconfig'],content)
        if os.name!='nt':self.assertEqual((self.project/rows[0]['path']).stat().st_mode&0o777,0o700)
    def test_conflicting_source_entries_rejected(self):
        p=self.source/'config/my_preload_file_contexts'
        p.write_text(p.read_text()+'/my_preload/system/app/TasWallet/TasWallet.apk u:object_r:vendor_file:s0\n')
        with self.assertRaisesRegex(ValueError,'Conflicting'):self.rows()


    def test_new_app_without_stale_files_is_allowed(self):
        self.assertEqual(stale_artifacts(self.project, ['system/system/priv-app/Account/Account.apk']), [])
    def test_missing_apk_stale_siblings_removed_with_metadata(self):
        rel='system/system/priv-app/Account/Account.apk'
        stale=rel+'.fsv_meta'
        target=self.project/stale;target.parent.mkdir()
        target.write_bytes(b'stale')
        context=self.project/'config/system_file_contexts'
        config=self.project/'config/system_fs_config'
        context.write_text(context.read_text()+'/'+stale+' u:object_r:system_file:s0\n')
        config.write_text(config.read_text()+stale+' 0 0 0644\n')
        paths=stale_artifacts(self.project,[rel])
        self.assertEqual(paths,[stale])
        remove_stale(PORT,self.project,paths,self.root/'stale.json')
        self.assertFalse(target.exists())
        self.assertNotIn(stale,context.read_text())
        self.assertNotIn(stale,config.read_text())
    def test_stale_carrier_directory_rejected(self):
        rel='system/system/priv-app/Account.apk'
        (self.project/rel).mkdir()
        with self.assertRaisesRegex(ValueError,'not regular'):stale_artifacts(self.project,[rel])

    def test_new_carriers_allow_absent_targets_and_find_sidecars(self):
        rel='system/system/priv-app/FinShellWallet/FinShellWallet.apk'
        self.assertEqual(stale_artifacts(self.project,[rel,'system/system/framework/cos-wallet/oplus-fwk.jar']),[])
        parent=(self.project/rel).parent;parent.mkdir()
        sidecar=parent/'FinShellWallet.apk.fsv_meta';sidecar.write_bytes(b'stale')
        self.assertEqual(stale_artifacts(self.project,[rel]),[sidecar.relative_to(self.project).as_posix()])
    def test_stale_target_symlink_and_directory_rejected(self):
        rel='system/system/priv-app/Bad.apk'
        path=self.project/rel;path.symlink_to(self.a/'TasWallet.apk')
        with self.assertRaisesRegex(ValueError,'Symlink'):stale_artifacts(self.project,[rel])
        path.unlink();path.mkdir()
        with self.assertRaisesRegex(ValueError,'not regular'):stale_artifacts(self.project,[rel])

if __name__=='__main__':unittest.main()
