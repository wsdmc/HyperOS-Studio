"""Read-only packing guards on temporary profiles; never invokes metadata or mkfs."""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import pack_partitions as pack
from policy_state import LAYOUT

UUID_A = '11111111-1111-4111-8111-111111111111'
UUID_B = '22222222-2222-4222-8222-222222222222'
PROFILES = {
    'DNA_config': ('{part}_fsconfig.txt', '{part}_contexts.txt'),
    'config': ('{part}_fs_config', '{part}_file_contexts'),
}


class PackPreflightTests(unittest.TestCase):
    def fixture(self, root, profiles):
        project = root/'project'
        project.mkdir()
        for part in pack.PARTS:
            (project/part).mkdir()
        for profile in profiles:
            directory = project/profile
            directory.mkdir()
            for part in pack.PARTS:
                fs, contexts = [directory/template.format(part=part) for template in PROFILES[profile]]
                fs.write_text(part+' 0 0 0755\n')
                contexts.write_text('/'+part+r'(/.*)? u:object_r:vendor_file:s0'+'\n')
                uuid = UUID_A if profile == 'DNA_config' else UUID_B
                (directory/(part+'_fs_options')).write_text('Filesystem UUID: '+uuid+'\n')
        for relative in LAYOUT:
            directory = project/relative
            directory.mkdir(parents=True, exist_ok=True)
            (directory/'policy.cil').write_text('(type fixture_t)\n')
        record = root/'policy.json'
        record.write_text(json.dumps({
            'compiled': True, 'project_written': True, 'project': str(project),
            'policy_identity_kind': 'local_stat_v1; freshness only, no digest',
            'policy_input_identity': pack.collect_policy_identity(project),
        }))
        return project, record

    def test_profile_options_follow_same_authoritative_selection(self):
        for profiles in (('DNA_config',), ('config',), ('DNA_config', 'config')):
            with self.subTest(profiles=profiles), tempfile.TemporaryDirectory() as temporary:
                project, record = self.fixture(pathlib.Path(temporary), profiles)
                selected = 'DNA_config' if 'DNA_config' in profiles else 'config'
                self.assertEqual(pack.fs_options_path(project, 'vendor').parent.name, selected)
                uuids = pack.preflight_partitions(project, ['vendor', 'odm'])
                expected = UUID_A if selected == 'DNA_config' else UUID_B
                self.assertEqual(uuids, {'vendor': expected, 'odm': expected})

    def test_policy_record_requires_true_success_and_matching_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, record = self.fixture(pathlib.Path(temporary), ('config',))
            self.assertTrue(pack.validate_policy_record(project, record)['compiled'])
            cases = [
                {'compiled': True, 'project_written': True, 'project': str(project.parent/'other')},
                {'compiled': True, 'project_written': True},
                {'compiled': 1, 'project_written': True, 'project': str(project)},
                {'compiled': True, 'project_written': False, 'project': str(project)},
            ]
            for value in cases:
                record.write_text(json.dumps(value))
                with self.subTest(value=value), self.assertRaises(RuntimeError):
                    pack.validate_policy_record(project, record)

    def test_policy_identity_rejects_old_records_and_invalid_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, record = self.fixture(pathlib.Path(temporary), ('config',))
            good = json.loads(record.read_text())
            cases = []
            for key in ('policy_input_identity', 'policy_identity_kind'):
                old = dict(good)
                old.pop(key)
                cases.append(old)
            malformed = json.loads(record.read_text())
            next(iter(malformed['policy_input_identity'].values()))['st_size'] = True
            cases.append(malformed)
            for value in cases:
                record.write_text(json.dumps(value))
                with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, 'rerun policy'):
                    pack.validate_policy_record(project, record)

    def test_policy_identity_detects_changes_additions_and_removals(self):
        for mutation in ('change', 'add', 'remove', 'metadata', 'profile'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                project, record = self.fixture(pathlib.Path(temporary), ('DNA_config', 'config'))
                policy = project/'vendor/etc/selinux/policy.cil'
                if mutation == 'change':
                    policy.write_text('(type fixture_changed_t)\n')
                elif mutation == 'add':
                    (policy.parent/'new.cil').write_text('(type fixture_new_t)\n')
                elif mutation == 'remove':
                    policy.unlink()
                elif mutation == 'metadata':
                    with (project/'DNA_config/vendor_contexts.txt').open('a') as stream:
                        stream.write('# updated contexts\n')
                else:
                    for path in (project/'DNA_config').iterdir():
                        path.unlink()
                    (project/'DNA_config').rmdir()
                with self.assertRaisesRegex(RuntimeError, 'rerun policy'):
                    pack.validate_policy_record(project, record)

    def test_stale_policy_stops_before_metadata_and_existing_image_deletion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            project, record = self.fixture(root, ('config',))
            (project/'system/system/etc/selinux/policy.cil').write_text('(type late_t)\n')
            out = root/'out'
            (out/'images').mkdir(parents=True)
            image = out/'images/vendor.img'
            image.write_bytes(b'user-existing-image')
            argv = ['pack', '--project', str(project), '--out', str(out), '--record-dir', str(root/'records'),
                    '--policy-record', str(record), '--part', 'vendor']
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(pack, 'security_patch', return_value={'target': '2026-11-01'}), mock.patch.object(pack, 'metadata') as metadata, self.assertRaisesRegex(RuntimeError, 'rerun policy'):
                pack.main()
            metadata.assert_not_called()
            self.assertEqual(image.read_bytes(), b'user-existing-image')
            self.assertFalse((root/'records').exists())

    def test_missing_later_uuid_prevents_metadata_and_image_deletion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            project, record = self.fixture(root, ('config',))
            (project/'config/odm_fs_options').unlink()
            out = root/'out'
            (out/'images').mkdir(parents=True)
            old = out/'images/vendor.img'
            old.write_bytes(b'user-existing-image')
            argv = ['pack', '--project', str(project), '--out', str(out), '--record-dir', str(root/'records'),
                    '--policy-record', str(record), '--part', 'vendor', '--part', 'odm']
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(pack, 'security_patch', return_value={'target': '2026-11-01'}), mock.patch.object(pack, 'metadata') as metadata, self.assertRaises(RuntimeError):
                pack.main()
            metadata.assert_not_called()
            self.assertEqual(old.read_bytes(), b'user-existing-image')
            self.assertFalse((root/'records').exists())

    def test_duplicate_uuid_partial_image_and_wrong_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            project, record = self.fixture(root, ('config',))
            options = project/'config/vendor_fs_options'
            options.write_text('Filesystem UUID: '+UUID_B+'\nFilesystem UUID: '+UUID_B+'\n')
            with self.assertRaises(RuntimeError):
                pack.source_uuid(project, 'vendor')
            options.write_text('Filesystem UUID: '+UUID_B+'\n')
            out = root/'out'
            (out/'images').mkdir(parents=True)
            partial = out/'images/vendor.img.building'
            partial.write_bytes(b'partial')
            argv = ['pack', '--project', str(project), '--out', str(out), '--record-dir', str(root/'records'),
                    '--policy-record', str(record), '--part', 'vendor']
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(pack, 'security_patch', return_value={'target': '2026-11-01'}), mock.patch.object(pack, 'metadata') as metadata, self.assertRaises(RuntimeError):
                pack.main()
            metadata.assert_not_called()
            self.assertEqual(partial.read_bytes(), b'partial')
            partial.unlink()
            (out/'partition_build.json').write_text(json.dumps({'project': str(root/'other'), 'partitions': {}}))
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(pack, 'security_patch', return_value={'target': '2026-11-01'}), mock.patch.object(pack, 'metadata') as metadata, self.assertRaises(RuntimeError):
                pack.main()
            metadata.assert_not_called()

    def test_metadata_only_preflight_does_not_require_uuid_or_mutate(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, record = self.fixture(pathlib.Path(temporary), ('config',))
            (project/'config/vendor_fs_options').unlink()
            mode = (project/'vendor').stat().st_mode
            self.assertEqual(pack.preflight_partitions(project, ['vendor'], metadata_only=True), {})
            self.assertEqual((project/'vendor').stat().st_mode, mode)


if __name__ == '__main__':
    unittest.main()
