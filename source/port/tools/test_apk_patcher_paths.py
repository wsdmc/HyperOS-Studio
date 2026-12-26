#!/usr/bin/env python3
"""Disposable ZIP/JAR/APK fixtures for path isolation; no real ROM inputs."""
from pathlib import Path
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

import apk_patcher_paths as guard
from apk_signing_block import insert_signing_block, read_signing_block

TOOLS = Path(__file__).resolve().parent
FINALIZER = TOOLS / 'apk_patcher.sh'


class Fixture:
    def __init__(self, root, kind='jar'):
        self.root = root
        self.session = root / 'session'
        self.session.mkdir()
        self.decoded = self.session / 'decoded'
        self.decoded.mkdir()
        self.archive = root / ('input.' + kind)
        self.kind = kind
        self.target = root / 'untouched.bin'
        self.target.write_bytes(b'production-like sentinel')
        with zipfile.ZipFile(self.archive, 'w') as archive:
            archive.writestr('classes.dex', b'old dex')
            archive.writestr('META-INF/CERT.SF', b'preserved original metadata')
        if kind == 'apk':
            # Structurally valid opaque signing-material fixture; not a trusted
            # cryptographic signature. Verify preservation, never authenticity.
            value = b'opaque fixture signing data'
            pairs = struct.pack('<QI', len(value) + 4, 0x7109871A) + value
            size = len(pairs) + 24
            block = struct.pack('<Q', size) + pairs + struct.pack('<Q', size) + b'APK Sig Block 42'
            block_path = root / 'block'
            block_path.write_bytes(block)
            insert_signing_block(self.archive, block_path)
        shutil.copyfile(self.archive, self.session / 'original.archive')
        (self.session / 'archive.path').write_text(str(self.archive) + '\n')
        (self.session / 'archive.kind').write_text(kind + '\n')
        (self.session / 'ready').touch()
        (self.session / 'changed.entries').write_text('classes.dex\n')
        self.rebuilt = root / 'rebuilt-fixture.zip'
        with zipfile.ZipFile(self.rebuilt, 'w') as archive:
            archive.writestr('classes.dex', b'new dex')
            archive.writestr('META-INF/CERT.SF', b'irrelevant rebuilt signature')
        py_bin = Path(sys.executable).as_posix()
        self.fake = root / 'apktool-fixture'
        self.fake.write_text('#!/usr/bin/env bash\n'
                             f'"{py_bin}" -c \'import os, shutil, sys\nfrom pathlib import Path\n'
                             'Path(os.environ["BUILDER_CALLED"]).touch()\n'
                             'out=Path(sys.argv[sys.argv.index("-o")+1])\n'
                             'if os.environ.get("BUILDER_LINK"): out.symlink_to(os.environ["BUILDER_LINK"])\n'
                             'else: shutil.copyfile(os.environ["REBUILT_FIXTURE"],out)\n\' "$@"\n')
        self.fake.chmod(0o755)
        self.align = root / 'zipalign-fixture'
        self.align.write_text('#!/usr/bin/env bash\n'
                              f'"{py_bin}" -c \'import shutil,sys\nshutil.copyfile(sys.argv[-2],sys.argv[-1])\' "$@"\n')
        self.align.chmod(0o755)
        self.marker = root / 'builder-called'
        self.archive_before = self.archive.read_bytes()

    def run(self, action='finalize', *, session=None, archive=None, extra=None, entry='classes.dex'):
        tool_str = self.fake.as_posix() if os.name == 'nt' else str(self.fake)
        align_str = self.align.as_posix() if os.name == 'nt' else str(self.align)
        finalizer_str = FINALIZER.as_posix() if os.name == 'nt' else str(FINALIZER)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', FIX_SESSION=str(session or self.session),
                   FIX_ARCHIVE=str(archive or self.archive), FIX_KIND=self.kind, FIX_TOOL=tool_str,
                   FIX_ALIGN=align_str, FIX_ACTION=action, FIX_ENTRY=entry,
                   BUILDER_CALLED=str(self.marker), REBUILT_FIXTURE=str(self.rebuilt))
        env.update(extra or {})
        code = '''source "$1"
SESSION_DIR="$FIX_SESSION"
SESSION_ARCHIVE_PATH="$FIX_ARCHIVE"
SESSION_ARCHIVE_KIND="$FIX_KIND"
SESSION_DECODE_DIR="$SESSION_DIR/decoded"
SESSION_SNAPSHOT_DIR="$SESSION_DIR/snapshot"
APK_PATCHER_APKTOOL_COMMAND=("$FIX_TOOL")
apk_patcher_resolve_apktool() { APK_PATCHER_APKTOOL_COMMAND=("$FIX_TOOL"); }
apk_patcher_resolve_zipalign() { APK_PATCHER_ZIPALIGN_COMMAND="$FIX_ALIGN"; }
case "$FIX_ACTION" in
finalize) apk_patcher_finalize || exit 1 ;;
open) apk_patcher_open "$FIX_SESSION" "$FIX_ARCHIVE" "$FIX_KIND" || exit 1 ;;
entry) apk_patcher_record_entry "$FIX_ENTRY" || exit 1 ;;
snapshot) apk_patcher_snapshot || exit 1 ;;
esac
'''
        # Deliberately no set -e: finalizer must fail safely when used under ||.
        return subprocess.run(['bash', '-c', code, 'fixture', finalizer_str], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


class PathIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='apk-path-isolation-')
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def fixture(self, kind='jar'):
        root = Path(tempfile.mkdtemp(dir=self.root))
        return Fixture(root, kind)

    def refused(self, fixture, **kwargs):
        result = fixture.run(**kwargs)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(fixture.marker.exists(), result.stdout)
        self.assertEqual(fixture.target.read_bytes(), b'production-like sentinel')
        if not fixture.archive.is_symlink():
            self.assertEqual(fixture.archive.read_bytes(), fixture.archive_before)

    def test_legal_jar_and_idempotent_finalize(self):
        fixture = self.fixture()
        fixture.archive.chmod(0o640)
        result = fixture.run()
        self.assertEqual(result.returncode, 0, result.stdout)
        with zipfile.ZipFile(fixture.archive) as archive:
            self.assertEqual(archive.read('classes.dex'), b'new dex')
            self.assertEqual(archive.read('META-INF/CERT.SF'), b'preserved original metadata')
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE(fixture.archive.stat().st_mode), 0o640)
        before = fixture.archive.read_bytes()
        self.assertEqual(fixture.run().returncode, 0)
        self.assertEqual(fixture.archive.read_bytes(), before)

    def test_legal_apk_preserves_signing_material(self):
        fixture = self.fixture('apk')
        before = read_signing_block(fixture.archive_before)[0]
        result = fixture.run()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(read_signing_block(fixture.archive.read_bytes())[0], before)
        with zipfile.ZipFile(fixture.archive) as archive:
            self.assertEqual(archive.read('classes.dex'), b'new dex')
            self.assertEqual(archive.read('META-INF/CERT.SF'), b'preserved original metadata')

    def test_existing_manually_seeded_session_without_optional_metadata(self):
        fixture = self.fixture()
        (fixture.session / 'archive.path').unlink()
        (fixture.session / 'archive.kind').unlink()
        result = fixture.run()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_regular_existing_open_stays_compatible(self):
        fixture = self.fixture()
        result = fixture.run(action='open')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(fixture.marker.exists())

    def test_completed_cleaned_session_remains_noop(self):
        fixture = self.fixture()
        (fixture.session / 'finalized').touch()
        fixture.decoded.rmdir()
        (fixture.session / 'original.archive').unlink()
        result = fixture.run()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(fixture.marker.exists())

    def test_relative_dotdot_regular_parent_is_supported(self):
        fixture = self.fixture()
        nested = fixture.root / 'nested'
        nested.mkdir()
        path = str(nested) + '/../' + fixture.archive.name
        self.assertEqual(guard.checked(path, 'file', True), fixture.archive)

    def test_every_intermediate_symlink_is_rejected(self):
        for name in guard.FILES + ('classes.dex',):
            with self.subTest(name=name):
                fixture = self.fixture()
                path = fixture.session / name
                path.unlink(missing_ok=True)
                path.symlink_to(fixture.target)
                self.refused(fixture)

    def test_dangling_symlink_is_rejected(self):
        fixture = self.fixture()
        (fixture.session / 'patched.archive').symlink_to(fixture.root / 'does-not-exist')
        self.refused(fixture)

    def test_parent_symlink_is_rejected(self):
        for action in ('open', 'finalize'):
            with self.subTest(action=action):
                fixture = self.fixture()
                alias = fixture.root / 'alias'
                alias.symlink_to(fixture.root, target_is_directory=True)
                self.refused(fixture, action=action, session=alias / 'session')

    def test_archive_parent_and_leaf_symlinks(self):
        for leaf in (True, False):
            fixture = self.fixture()
            if leaf:
                fixture.archive.unlink()
                fixture.archive.symlink_to(fixture.target)
                self.refused(fixture)
            else:
                alias = fixture.root / 'archive-parent'
                alias.symlink_to(fixture.root, target_is_directory=True)
                self.refused(fixture, archive=alias / fixture.archive.name)

    def test_decoded_root_and_nested_parent_symlinks(self):
        for nested in (True, False):
            fixture = self.fixture()
            if nested:
                (fixture.decoded / 'smali').symlink_to(fixture.root, target_is_directory=True)
            else:
                fixture.decoded.rmdir()
                fixture.decoded.symlink_to(fixture.root, target_is_directory=True)
            self.refused(fixture)

    def test_hardlinks_and_fifo_rejected(self):
        specials = ('hardlink', 'fifo') if hasattr(os, 'mkfifo') else ('hardlink',)
        for special in specials:
            fixture = self.fixture()
            path = fixture.session / 'patched.archive'
            if special == 'hardlink':
                os.link(fixture.target, path)
            else:
                os.mkfifo(path)
            self.refused(fixture)

    def test_malicious_changed_entry_rejected_before_build(self):
        for entry in ('../untouched.bin', '/tmp/output', 'decoded/x', 'original.archive',
                      'signing.before', '*', '-d', '..', 'classes.dex\x00'):
            fixture = self.fixture()
            (fixture.session / 'changed.entries').write_text(entry + '\n')
            self.refused(fixture)

    def test_register_entry_cannot_write_through_link(self):
        fixture = self.fixture()
        path = fixture.session / 'changed.entries'
        path.unlink()
        path.symlink_to(fixture.target)
        self.refused(fixture, action='entry')

    def test_open_original_archive_link_cannot_be_adopted(self):
        fixture = self.fixture()
        path = fixture.session / 'original.archive'
        path.unlink()
        path.symlink_to(fixture.archive)
        self.refused(fixture, action='open')

    def test_builder_symlink_output_is_rejected(self):
        fixture = self.fixture()
        result = fixture.run(extra={'BUILDER_LINK': str(fixture.target)})
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue(fixture.marker.exists())
        self.assertEqual(fixture.target.read_bytes(), b'production-like sentinel')
        self.assertEqual(fixture.archive.read_bytes(), fixture.archive_before)

    def test_snapshot_symlink_rejected(self):
        fixture = self.fixture()
        (fixture.session / 'snapshot').symlink_to(fixture.root, target_is_directory=True)
        self.refused(fixture, action='snapshot')

    def test_raw_dotdot_does_not_hide_symlink(self):
        fixture = self.fixture()
        alias = fixture.root / 'alias'
        alias.symlink_to(fixture.root, target_is_directory=True)
        with self.assertRaises(guard.PathError):
            guard.checked(str(alias) + '/../' + fixture.root.name + '/input.jar', 'file', True)

    def test_archive_metadata_mismatch(self):
        fixture = self.fixture()
        (fixture.session / 'archive.path').write_text(str(fixture.target))
        self.refused(fixture)

    def test_output_cannot_alias_original_intermediate(self):
        fixture = self.fixture()
        original = fixture.session / 'original.archive'
        (fixture.session / 'archive.path').write_text(str(original))
        self.refused(fixture, archive=original)


if __name__ == '__main__':
    unittest.main(verbosity=2)
