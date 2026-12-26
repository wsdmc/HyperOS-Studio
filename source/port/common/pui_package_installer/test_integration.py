"""Exercise installer replacement and real partition helpers in disposable trees."""
from pathlib import Path
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

import prepare
from build_project import discover, is_pui_installer
from apk_io import apk_info

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[1]
PAYLOAD = HERE / 'assets/PackageInstaller.apk'
PACKAGE = 'com.miui.packageinstaller'
TARGET = 'system/system/priv-app/PackageInstaller/PackageInstaller.apk'
OLD_BLOCK = ('<privapp-permissions package="com.miui.packageinstaller">\r\n'
             '    <permission name="old.permission"/>\r\n'
             '</privapp-permissions>')
UNRELATED_XML = ('<?xml version="1.0" encoding="utf-8"?>\r\n<permissions>\r\n'
                 '<!-- 中文: <privapp-permissions package="com.miui.packageinstaller">'
                 '<permission name="comment.only"/></privapp-permissions> -->\r\n'
                 '<privapp-permissions package="unrelated.app"><permission name="keep"/></privapp-permissions>\r\n')


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))


def snapshot(root):
    return {p.relative_to(root).as_posix():
            ('link', os.readlink(p)) if p.is_symlink() else
            ('file', p.read_bytes(), stat.S_IMODE(p.stat().st_mode), p.stat().st_mtime_ns)
            for p in root.rglob('*') if p.is_symlink() or p.is_file()}


class XmlBoundaries(unittest.TestCase):
    def test_comments_crlf_unicode_and_neighbors(self):
        data = UNRELATED_XML + '  ' + OLD_BLOCK + '\r\n</permissions>\r\n'
        self.assertEqual(prepare.remove_old_block(data, 'fixture'),
                         UNRELATED_XML + '  \r\n</permissions>\r\n')

    def test_inline_self_closing_and_duplicate_blocks(self):
        first = "<privapp-permissions package='com.miui.packageinstaller'/>"
        second = '<privapp-permissions other="a > b" package="com.miui.packageinstaller" />'
        data = '<permissions>' + first + '<permission name="keep"/>' + second + '</permissions>'
        self.assertEqual(prepare.remove_old_block(data, 'fixture'),
                         '<permissions><permission name="keep"/></permissions>')

    def test_comment_only_unchanged(self):
        data = UNRELATED_XML + '</permissions>\r\n'
        self.assertEqual(prepare.remove_old_block(data, 'fixture'), data)

    def test_dtd_rejected(self):
        data = '<!DOCTYPE permissions [<!ENTITY old "old.permission">]><permissions>' + OLD_BLOCK + '</permissions>'
        with self.assertRaisesRegex(ValueError, 'DTD'):
            prepare.remove_old_block(data, 'fixture')

    def test_bom_and_multiline_attributes(self):
        block = '<privapp-permissions\n package = "com.miui.packageinstaller"\n />'
        data = '\ufeff<permissions>' + block + '<permission name="keep"/></permissions>'
        self.assertEqual(prepare.remove_old_block(data, 'fixture'),
                         '\ufeff<permissions><permission name="keep"/></permissions>')


class ModuleIntegration(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix='pui-integration-')
        self.project = Path(self.work.name) / 'project'
        self.project.mkdir()

    def tearDown(self):
        self.work.cleanup()

    def fixture(self, profiles=('config',)):
        p = self.project
        write(p / TARGET, b'previous installer')
        (p / TARGET).chmod(0o640)
        write(p / 'product/priv-app/MIUIPackageInstaller/MIUIPackageInstaller.apk', b'previous MIUI')
        write(p / 'product/priv-app/MIUIPackageInstaller/oat/arm64/MIUIPackageInstaller.odex', b'old product oat')
        self.removals = ['system/system/priv-app/PackageInstaller/oat/arm64/PackageInstaller.odex']
        self.removals += [TARGET + suffix for suffix in ('.fsv_meta', '.prof', '.prof.fsv_meta', '.dm', '.idsig')]
        for relative in self.removals:
            write(p / relative, b'stale')
        write(p / 'system/system/priv-app/PackageInstallerBackup/keep.txt', b'keep sibling')
        write(p / 'product/priv-app/MIUIPackageInstallerBackup/keep.txt', b'keep sibling')
        self.product_xml = p / 'product/etc/permissions/privapp-permissions-product.xml'
        write(self.product_xml, UNRELATED_XML + '  ' + OLD_BLOCK + '\r\n</permissions>\r\n')
        self.product_xml.chmod(0o640)
        write(p / 'system/system/etc/permissions/unrelated.xml', b'<permissions><permission name="keep"/></permissions>\r\n')
        (p / 'system/system/etc/permissions/unrelated-link.xml').symlink_to('unrelated.xml')
        (p / 'product/etc/permissions/unrelated-link.xml').symlink_to('privapp-permissions-product.xml')
        write(p / 'system/system/etc/permissions/subdir/keep.txt', b'untouched')
        (p / 'system/system/etc/permissions/subdir/link').symlink_to('keep.txt')
        for profile in profiles:
            directory = p / profile
            directory.mkdir()
            for part in ('system', 'product'):
                paths = [part] + [x.relative_to(p).as_posix() for x in sorted((p / part).rglob('*')) if not x.is_symlink()]
                contexts = '\n'.join('/' + x.replace('.', r'\.') + ' u:object_r:system_file:s0' for x in paths) + '\n'
                configs = '\n'.join(x + ' 0 0 0644' for x in paths) + '\n'
                contexts += ('/' + part + '/keep_duplicate u:object_r:system_file:s0\n') * 2
                configs += (part + '/keep_duplicate 0 0 0644\n') * 2
                context_name = part + ('_contexts.txt' if profile == 'DNA_config' else '_file_contexts')
                config_name = part + ('_fsconfig.txt' if profile == 'DNA_config' else '_fs_config')
                write(directory / context_name, '# comment stays\n' + contexts)
                write(directory / config_name, '# comment stays\n' + configs)
                (directory / context_name).chmod(0o640)
                (directory / config_name).chmod(0o640)

    def run_module(self, success=True):
        result = subprocess.run(['bash', str(PORT / 'port_main.sh'), '--project-dir', str(self.project),
                                 'common/pui_package_installer'], capture_output=True, text=True,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def verify(self, profile):
        p = self.project
        self.assertEqual((p / TARGET).read_bytes(), PAYLOAD.read_bytes())
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE((p / TARGET).stat().st_mode), 0o640)
        self.assertFalse((p / prepare.PRODUCT).exists())
        for relative in self.removals:
            self.assertFalse((p / relative).exists(), relative)
        self.assertEqual(self.product_xml.read_bytes(), (UNRELATED_XML + '  \r\n</permissions>\r\n').encode())
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE(self.product_xml.stat().st_mode), 0o640)
        grants = prepare.ET.fromstring((p / prepare.PERMISSIONS).read_bytes())
        block = grants.find("privapp-permissions[@package='com.miui.packageinstaller']")
        self.assertIsNotNone(block)
        self.assertEqual({node.attrib['name'] for node in block}, set(prepare.GRANTS))
        for part in ('system', 'product'):
            context_file = p / profile / (part + ('_contexts.txt' if profile == 'DNA_config' else '_file_contexts'))
            fs_file = p / profile / (part + ('_fsconfig.txt' if profile == 'DNA_config' else '_fs_config'))
            for meta in (context_file, fs_file):
                data = meta.read_text()
                self.assertIn('# comment stays', data)
                self.assertIn('PackageInstallerBackup/keep', data)
                self.assertNotIn('/oat/', data)
                self.assertNotIn('PackageInstaller\\.apk\\.prof', data)
                self.assertNotIn('PackageInstaller.apk.prof', data)
                if os.name != 'nt':
                    self.assertEqual(stat.S_IMODE(meta.stat().st_mode), 0o640)
                self.assertEqual(data.count('/keep_duplicate '), 1)
                if part == 'product':
                    self.assertNotIn('/MIUIPackageInstaller/', data)
            if part == 'system':
                self.assertEqual(fs_file.read_text().count('system/system/etc/permissions/privapp-permissions-pui-installer.xml 0 0 0644'), 1)
                self.assertEqual(context_file.read_text().count('/system/system/etc/permissions/privapp-permissions-pui-installer\\.xml u:object_r:system_file:s0'), 1)

    def check_profile(self, profiles):
        self.fixture(profiles)
        before = snapshot(self.project)
        self.run_module()
        self.verify(profiles[0])
        after = snapshot(self.project)
        for relative, data in before.items():
            if 'unrelated' in relative or '/subdir/' in relative or 'Backup' in relative:
                self.assertEqual(after[relative], data)
            if relative.startswith('config/') and len(profiles) == 2:
                self.assertEqual(after[relative], data)
        self.run_module()
        self.assertEqual(snapshot(self.project), after)

    def test_config(self):
        self.check_profile(('config',))

    def test_dna_config(self):
        self.check_profile(('DNA_config',))

    def test_dna_priority(self):
        self.check_profile(('DNA_config', 'config'))

    def test_missing_system_target_keeps_product(self):
        self.fixture()
        (self.project / TARGET).unlink()
        before = snapshot(self.project)
        self.run_module()
        self.assertEqual(snapshot(self.project), before)

    def test_unsafe_removal_fails_before_write(self):
        self.fixture()
        (self.project / prepare.PRODUCT / 'outside-link').symlink_to(self.project.parent)
        before = snapshot(self.project)
        self.run_module(False)
        self.assertEqual(snapshot(self.project), before)

    def test_privacy_discovers_real_miui_and_skips_pui(self):
        pui = self.project / TARGET
        pui.parent.mkdir(parents=True)
        shutil.copyfile(PAYLOAD, pui)
        config = {'installer': {'package': PACKAGE,
                               'paths': ['product/priv-app/MIUIPackageInstaller/MIUIPackageInstaller.apk']}}
        self.assertTrue(is_pui_installer(pui, apk_info(pui)))
        self.assertEqual(discover(self.project, ['installer'], config), {'installer': []})
        with ZipFile(PAYLOAD) as archive:
            manifest = archive.read('AndroidManifest.xml')
        name = 'com.panl.installer.InstallerApp'
        encoding = 'utf-8' if name.encode() in manifest else 'utf-16le'
        app = name.encode(encoding)
        self.assertEqual(manifest.count(app), 1)
        # Binary-AXML fixture preserves lengths; only the application class differs.
        manifest = manifest.replace(app, ('legacy.' + 'A' * (len(name) - 7)).encode(encoding))
        legacy = self.project / config['installer']['paths'][0]
        legacy.parent.mkdir(parents=True)
        with ZipFile(legacy, 'w') as archive:
            archive.writestr('AndroidManifest.xml', manifest)
            archive.writestr('classes.dex', b'fixture-dex')
        self.assertFalse(is_pui_installer(legacy, apk_info(legacy)))
        found = discover(self.project, ['installer'], config)
        self.assertEqual([x[0] for x in found['installer']], [legacy])


if __name__ == '__main__':
    unittest.main(verbosity=2)
