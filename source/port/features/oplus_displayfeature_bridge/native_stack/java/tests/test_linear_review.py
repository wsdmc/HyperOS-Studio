"""Portable admission/staging regressions; no real APK or external tools are run."""
import importlib.util
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch as mock

JAVA = Path(__file__).resolve().parents[1]
PORT = JAVA.parents[3]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


linear = load('linear_review_patch', JAVA / 'linear_patch.py')
build = load('linear_review_build', JAVA / 'build.py')
native = linear.load_native(PORT)
OWNER = 'Lcom/android/systemui/controlcenter/policy/BrightnessUtils;'
SUFFIX = 'com/android/systemui/controlcenter/policy/BrightnessUtils.smali'


def fixture(owner=OWNER):
    return ('.class public final ' + owner + '\n.super Ljava/lang/Object;\n'
            '.field public static final GAMMA_SPACE_MAX:I = 0x3fff\n'
            '.method public static convertGammaToLinearFloat(IFF)F\n.locals 3\n'
            + linear.FORWARD_STOCK + '.end method\n'
            '.method public static convertLinearToGammaFloat(FFF)I\n.locals 0\n'
            + linear.INVERSE_PREFIX + linear.INVERSE_HIGH[0] + linear.INVERSE_SUFFIX
            + '.end method\n'
            '.method public static unrelated()I\n.locals 1\nconst/4 v0, 0x7\nreturn v0\n.end method\n'
            ).replace('Lslider/Owner;', owner)


def write_target(session, suffix=SUFFIX, text=None, dex='smali_classes9'):
    target = session / 'decoded' / dex / suffix
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(fixture() if text is None else text, encoding='utf-8')
    return target


class LinearReviewTests(unittest.TestCase):
    def refuse(self, text):
        with self.assertRaises(RuntimeError):
            linear.patch_class(native, text)

    def test_exact_maximum_field(self):
        self.refuse(fixture().replace('.field public static final GAMMA_SPACE_MAX:I',
                                      '.field public static final NOT_GAMMA_SPACE_MAX:I'))

    def test_invalid_operand_ranges(self):
        self.refuse(fixture().replace('.locals 3', '.locals 0', 1))
        self.refuse(fixture().replace('int-to-float p0, p0', 'int-to-float p3, p3'))
        self.refuse(fixture().replace('cmpg-float v2, p0, v0', 'cmpg-float v15, p0, v0'))

    def test_register_permutation_and_parameter_aliases(self):
        for physical in (False, True):
            with self.subTest(physical=physical):
                text = fixture()
                body = native.one(native.methods(text, 'convertGammaToLinearFloat(IFF)F'), 'forward').group()
                permutation = {'0': 'v2', '1': 'v0', '2': 'v1'}
                changed = re.sub(r'\bv([012])\b', lambda m: permutation[m[1]], body)
                if physical:
                    changed = re.sub(r'\bp([012])\b', lambda m: 'v' + str(int(m[1]) + 3), changed)
                    changed = changed.replace('.locals 3', '.registers 6')
                updated, report = linear.patch_class(native, text.replace(body, changed))
                self.assertEqual(len(report['changed_methods']), 2)
                second, repeated = linear.patch_class(native, updated)
                self.assertEqual(second, updated)
                self.assertEqual(repeated['changed_methods'], [])

    def test_exception_and_branch_changes_refused(self):
        self.refuse(fixture().replace('if-gtz v2, :high', 'if-gtz v2, :end'))
        self.refuse(fixture().replace('    return p0',
                                     ':try_end\n.catchall {:try_start .. :try_end} :end\n    return p0', 1)
                    .replace('.locals 3', '.locals 3\n:try_start', 1))

    def test_duplicate_method_refused(self):
        duplicate = native.one(native.methods(fixture(), 'unrelated()I'), 'unrelated').group()
        self.refuse(fixture() + duplicate + '\n')

    def test_descriptor_path_conflict_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            target = write_target(session, text=fixture('Lother/BrightnessUtils;'))
            before = target.read_bytes()
            with self.assertRaises(RuntimeError):
                linear.patch_session(session, 'SystemUI', PORT, session / 'report')
            self.assertEqual(target.read_bytes(), before)
            self.assertFalse((session / 'changed.entries').exists())

    def test_duplicate_class_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            first = write_target(session)
            second = write_target(session, dex='smali_classes12')
            before = [first.read_bytes(), second.read_bytes()]
            with self.assertRaises(RuntimeError):
                linear.patch_session(session, 'SystemUI', PORT, session / 'report')
            self.assertEqual([first.read_bytes(), second.read_bytes()], before)
            self.assertFalse((session / 'changed.entries').exists())

    def test_plugin_all_classes_preflight_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            first = write_target(session)
            settings_suffix = 'com/android/settingslib/display/BrightnessUtils.smali'
            second = write_target(session, suffix=settings_suffix,
                                  text=fixture('Lcom/android/settingslib/display/BrightnessUtils;')
                                  .replace('->exp(F)F', '->sqrt(F)F'))
            before = [first.read_bytes(), second.read_bytes()]
            (session / 'changed.entries').write_text('classes2.dex\n', encoding='utf-8')
            with self.assertRaises(RuntimeError):
                linear.patch_session(session, 'SystemUIPlugin', PORT, session / 'report')
            self.assertEqual([first.read_bytes(), second.read_bytes()], before)
            self.assertEqual((session / 'changed.entries').read_text(), 'classes2.dex\n')

    def test_dex_relocation_and_repeat_preserve_existing_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            target = write_target(session)
            (session / 'changed.entries').write_text('classes2.dex\n', encoding='utf-8')
            report = linear.patch_session(session, 'SystemUI', PORT, session / 'report')
            self.assertEqual(report['classes'][0]['entry'], 'classes9.dex')
            self.assertEqual(set((session / 'changed.entries').read_text().splitlines()),
                             {'classes2.dex', 'classes9.dex'})
            before = target.read_bytes(), (session / 'changed.entries').read_bytes()
            repeated = linear.patch_session(session, 'SystemUI', PORT, session / 'report')
            self.assertEqual(repeated['status'], 'already-linear')
            self.assertEqual((target.read_bytes(), (session / 'changed.entries').read_bytes()), before)

    def test_missing_systemui_cannot_report_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'project'
            project.mkdir()
            source = project / 'input.apk'
            source.write_bytes(b'fixture')

            class Runner:
                def __init__(self, *args):
                    pass

                def shell(self, label, body, session, candidate, kind):
                    (session / 'decoded').mkdir()
                    (session / 'ready').touch()
                    (session / 'original.archive').write_bytes(candidate.read_bytes())

            class Native:
                def class_owners(self, *args):
                    return {}

            class Api:
                def require_display_api(self, *args):
                    return {}

            class Patches:
                def patch_sessions(self, sessions, *args):
                    return dict(complete=True, cwb_migration={},
                                groups={'color': 'applied', 'flicker': 'applied', 'cwb': 'applied'},
                                seams=[], helper_manifest={name: {'prefixes': [], 'classes': [], 'sources': [],
                                                               'removed': []} for name in sessions})

            class Linear:
                def patch_session(self, *args):
                    return {'classes': []}

            class Signing:
                def read_signing_block(self, *args):
                    return b''

            modules = {'display_native_build': Native(), 'display_session_patches': Patches(),
                       'display_linear_slider': Linear(), 'display_api_check': Api(), 'display_signing': Signing()}
            (root / 'verifier').mkdir()
            with mock.object(build, 'safe_input', lambda project, relative: None if 'MiuiSystemUI' in relative else source), \
                    mock.object(build, 'Commands', Runner), \
                    mock.object(build, 'module', lambda name, path: modules[name]), \
                    mock.object(build, 'build_helpers', return_value={}), \
                    mock.object(build, 'prepare_verifier', return_value=(root / 'verifier', source)), \
                    mock.object(build, 'archive_contract', return_value={}):
                result = build.build(project, PORT, root / 'output')
            self.assertFalse(result['complete'])
            self.assertEqual(result['status'], 'incomplete')
            self.assertEqual(result['groups']['linear_slider'], 'partial_missing_carrier')
            self.assertEqual(source.read_bytes(), b'fixture')


if __name__ == '__main__':
    unittest.main()
