"""Current-input, rerun, renamed APK and failed-anchor regression tests."""
from pathlib import Path
import json
import re
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parents[1]/'patches'))
import patch_decoded
import brightness_caps
import provider_semantic
import resource_compile


class DecodedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='run-', dir=HERE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def fixture(self, kind):
        decoded = self.root/'decoded'
        shutil.copytree(HERE/'fixtures'/kind, decoded)
        return decoded

    def patch(self, kind, decoded):
        return patch_decoded.patch(kind, decoded, self.root/'session', self.root/'report.json')

    def bytes(self, decoded):
        return {str(f.relative_to(decoded)):f.read_bytes() for f in decoded.rglob('*') if f.is_file()}

    def test_private_resource_qualifier_is_compiler_only_and_repeatable(self):
        d = self.root/'decoded'
        path = d/'res/values/dimens.xml';path.parent.mkdir(parents=True)
        path.write_bytes(b'<resources>\r\n<dimen name="test">@android:dimen/message_progress_dialog_top_padding</dimen>\r\n'
                         b'<dimen name="other">@android:dimen/app_icon_size</dimen>\r\n</resources>\r\n')
        session = self.root/'session';session.mkdir()
        selected = session/'changed.entries';selected.write_bytes(b'AndroidManifest.xml\nclasses3.dex\n')
        first = resource_compile.prepare(d)
        self.assertEqual(first['compiler_input_changes'], [{'file':'res/values/dimens.xml','references':1}])
        self.assertIn(b'@*android:dimen/message_progress_dialog_top_padding',path.read_bytes())
        self.assertIn(b'@android:dimen/app_icon_size',path.read_bytes())
        self.assertEqual(path.read_bytes().count(b'\r\n'),4)
        snapshot = path.read_bytes()
        self.assertEqual(resource_compile.prepare(d)['compiler_input_changes'], [])
        self.assertEqual(path.read_bytes(), snapshot)
        self.assertEqual(selected.read_bytes(),b'AndroidManifest.xml\nclasses3.dex\n')

    def test_security_current_and_repeat_without_comments(self):
        d = self.fixture('securitycenter')
        (self.root/'session').mkdir();(self.root/'session/changed.entries').write_text('classes7.dex\n')
        first = self.patch('securitycenter', d)
        self.assertEqual(first['required_entries'], ['AndroidManifest.xml','classes3.dex'])
        self.assertEqual(first['details']['provider']['providers_after'], 51)
        self.assertEqual(ET.parse(d/'AndroidManifest.xml').getroot().get(provider_semantic.A+'versionCode'), '2147483647')
        for f in d.glob('smali*/**/*.smali'):
            f.write_text(re.sub(r'(?m)^\s*#.*\n', '', f.read_text(encoding='utf-8')), encoding='utf-8')
        before = self.bytes(d)
        second = self.patch('securitycenter', d)
        self.assertEqual(second['status'], 'already-patched')
        self.assertEqual(self.bytes(d), before)
        self.assertEqual(second['changed_entries'], ['AndroidManifest.xml','classes3.dex','classes7.dex'])

    def test_apk_class_method_dex_renames(self):
        d = self.fixture('securitycenter')
        f = d/'smali_classes3/lh/h.smali'
        s = f.read_text(encoding='utf-8').replace('Llh/h;', 'Lnew/obfuscated/Class99;').replace('Lmh/f;', 'Lnew/Params;')
        for old,new in [('a','leaveX'),('b','startY'),('c','applyZ'),('k','writeQ')]:
            s = re.sub(r'(?<=->)'+old+r'(?=\()',new,s)
            s = re.sub(r'(?m)(^\.method [^\n]* )'+old+r'(?=\()',lambda m:m[1]+new,s)
        target=d/'smali_classes11/new/obfuscated/Class99.smali';target.parent.mkdir(parents=True)
        target.write_text(s,encoding='utf-8');f.unlink()
        report=self.patch('securitycenter',d)
        self.assertIn('classes11.dex',report['required_entries'])
        self.assertEqual(report['details']['refresh']['class'],'Lnew/obfuscated/Class99;')

    def test_redecoded_max_version_in_yaml_does_not_rebuild(self):
        d = self.fixture('securitycenter');self.patch('securitycenter', d)
        manifest = d/'AndroidManifest.xml'
        # Real Apktool 3 extracts this attribute into apktool.yml on decode.
        data = re.sub(rb' android:versionCode="[^"]+"', b'', manifest.read_bytes())
        manifest.write_bytes(data)
        before = self.bytes(d)
        report = self.patch('securitycenter', d)
        self.assertEqual(report['status'], 'already-patched')
        self.assertEqual(report['changed_files'], [])
        self.assertEqual(before, self.bytes(d))

    def test_version_only_patch_selects_manifest_without_original_attribute(self):
        d = self.fixture('securitycenter');self.patch('securitycenter', d)
        manifest = d/'AndroidManifest.xml';yaml = d/'apktool.yml'
        manifest.write_bytes(re.sub(rb' android:versionCode="[^"]+"', b'', manifest.read_bytes()))
        yaml.write_bytes(yaml.read_bytes().replace(b'versionCode: 2147483647', b'versionCode: 42'))
        report = self.patch('securitycenter', d)
        self.assertEqual(report['status'], 'patched')
        self.assertEqual(report['changed_files'], ['AndroidManifest.xml', 'apktool.yml'])
        self.assertIn('AndroidManifest.xml', report['required_entries'])
        self.assertEqual(ET.parse(manifest).getroot().get(provider_semantic.A+'versionCode'), '2147483647')
        self.assertIn(b'versionCode: 2147483647', yaml.read_bytes())

    def test_unrelated_refresh_writer_is_not_candidate(self):
        d=self.fixture('securitycenter')
        f=d/'smali_classes3/other/Writer.smali';f.parent.mkdir()
        f.write_text('.class public Lother/Writer;\n.super Ljava/lang/Object;\n'
                     '.method public f()V\n.locals 1\n'
                     'const-string v0, "user_refresh_rate"\nconst-string v0, "peak_refresh_rate"\n'
                     'const-string v0, "miui_refresh_rate"\nreturn-void\n.end method\n',encoding='utf-8')
        self.assertEqual(self.patch('securitycenter',d)['details']['refresh']['class'],'Llh/h;')

    def test_bad_refresh_writer_does_not_change_anything(self):
        d=self.fixture('securitycenter');f=d/'smali_classes3/lh/h.smali'
        f.write_text(f.read_text(encoding='utf-8').replace('"miui_refresh_rate"','"unknown_refresh"'),encoding='utf-8')
        before=self.bytes(d)
        with self.assertRaises(ValueError):self.patch('securitycenter',d)
        self.assertEqual(before,self.bytes(d))

    def test_version_maximum_keeps_version_name(self):
        d=self.fixture('securitycenter');f=d/'apktool.yml'
        y=f.read_text(encoding='utf-8');name=re.search(r'(?m)^\s+versionName:.*$',y)[0]
        f.write_text(re.sub(r'(?m)^(\s+versionCode:).*$',lambda m:m[1]+' 42',y),encoding='utf-8')
        manifest=d/'AndroidManifest.xml';s=manifest.read_text(encoding='utf-8')
        s=re.sub(r'android:versionCode="[^"]+"','android:versionCode="42"',s)
        manifest.write_text(s,encoding='utf-8')
        self.patch('securitycenter',d)
        self.assertEqual(ET.parse(manifest).getroot().get(provider_semantic.A+'versionCode'),'2147483647')
        self.assertIn(name,f.read_text(encoding='utf-8'))
        self.assertIn('versionCode: 2147483647',f.read_text(encoding='utf-8'))

    def test_bad_provider_does_not_partially_patch_refresh(self):
        d=self.fixture('securitycenter')
        f=d/'smali_classes2/com/miui/earthquakewarning/service/EarthDumpLogProvider.smali'
        f.write_text(f.read_text(encoding='utf-8').replace('return-object p1','const/4 p1, 0x0\nreturn-object p1'),encoding='utf-8')
        before=self.bytes(d)
        with self.assertRaises(ValueError):self.patch('securitycenter',d)
        self.assertEqual(before,self.bytes(d))

    def test_brightness_current_and_repeat_redecoded_labels(self):
        d=self.fixture('miui-services')
        first=self.patch('miui-services',d)
        self.assertEqual(first['required_entries'],['classes.dex'])
        f=next(d.glob('smali*/**/DisplayPowerControllerImpl.smali'))
        s=f.read_text(encoding='utf-8')
        s=s.replace(':invalid',':cond_0').replace(':unchanged',':cond_0').replace(':second',':cond_0').replace(':none',':cond_1')
        s=re.sub(r'(?m)^\s*#.*\n','',s)
        f.write_text(s,encoding='utf-8');before=self.bytes(d)
        self.assertEqual(self.patch('miui-services',d)['status'],'already-patched')
        self.assertEqual(before,self.bytes(d))

    def test_brightness_bad_anchor_leaves_all_methods_unchanged(self):
        d=self.fixture('miui-services');f=next(d.glob('smali*/**/DisplayPowerControllerImpl.smali'))
        f.write_text(f.read_text(encoding='utf-8').replace('Landroid/util/MathUtils;->min(FFF)F','Landroid/util/MathUtils;->max(FFF)F'),encoding='utf-8')
        before=self.bytes(d)
        with self.assertRaises(ValueError):self.patch('miui-services',d)
        self.assertEqual(before,self.bytes(d))

    def test_existing_partial_helper_rejected(self):
        d=self.fixture('miui-services');self.patch('miui-services',d)
        f=next(d.glob('smali*/**/DisplayPowerControllerImpl.smali'))
        f.write_text(f.read_text(encoding='utf-8').replace('cmpg-float v1, p0, v0','cmpl-float v1, p0, v0'),encoding='utf-8')
        with self.assertRaises(ValueError):self.patch('miui-services',d)

    def _write_obfuscated_brightness_utils(self, root_dir, owner='Lcom/miui/common/utils/p;',
                                           dex_dir='smali_classes2', domain_mode='const65535', inline_helpers=False):
        rel = owner[1:-1] + '.smali'
        path = root_dir / dex_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if domain_mode == 'const65535':
            field_decl = ''
            fwd_max = '    const v0, 0x477fff00    # 65535.0f'
            inv_max = '    const p2, 0x477fff00    # 65535.0f'
        elif domain_mode == 'const16383':
            field_decl = ''
            fwd_max = '    const v0, 0x467ffc00    # 16383.0f'
            inv_max = '    const p2, 0x467ffc00    # 16383.0f'
        else:
            field_decl = '.field public static zMax:I = 0x3fff\n'
            fwd_max = f'    sget v0, {owner}->zMax:I\n    int-to-float v0, v0'
            inv_max = f'    sget p2, {owner}->zMax:I\n    int-to-float p2, p2'
        exp_call = ('    float-to-double v0, p0\n    invoke-static {v0, v1}, Ljava/lang/Math;->exp(D)D\n'
                    '    move-result-wide v0\n    double-to-float p0, v0') if inline_helpers else f'    invoke-static {{p0}}, {owner}->fExp(F)F\n    move-result p0'
        log_call = ('    float-to-double v0, p0\n    invoke-static {v0, v1}, Ljava/lang/Math;->log(D)D\n'
                    '    move-result-wide v0\n    double-to-float p0, v0') if inline_helpers else f'    invoke-static {{p0}}, {owner}->fLog(F)F\n    move-result p0'
        locals_inv = '2' if inline_helpers else '0'
        locals_b = '3' if inline_helpers else '2'
        text = f'''.class public abstract {owner}
.super Ljava/lang/Object;
{field_decl}
.field private static final fa:F
.field private static final fb:F
.field private static final fc:F
.field private static final fd:F

.method static constructor <clinit>()V
    .locals 1
    const-string v0, "config_GammaLinearConvertRValue"
    const-string v0, "config_GammaLinearConvertAValue"
    const-string v0, "config_GammaLinearConvertBValue"
    const-string v0, "config_GammaLinearConvertCValue"
    const/high16 v0, 0x3f000000
    sput v0, {owner}->fa:F
    sput v0, {owner}->fb:F
    sput v0, {owner}->fc:F
    sput v0, {owner}->fd:F
    return-void
.end method

.method public static mIntFwd(III)I
    .locals {locals_b}
{fwd_max}
    int-to-float p0, p0
    div-float/2addr p0, v0
    sget v0, {owner}->fa:F
    cmpg-float v1, p0, v0
    if-gtz v1, :cond_0
    mul-float/2addr p0, p0
    goto :goto_0
    :cond_0
    sget v0, {owner}->fd:F
    sub-float/2addr p0, v0
    sget v0, {owner}->fb:F
    div-float/2addr p0, v0
{exp_call}
    sget v0, {owner}->fc:F
    add-float/2addr p0, v0
    :goto_0
    int-to-float p1, p1
    int-to-float p2, p2
    const/high16 v0, 0x41400000
    div-float/2addr p0, v0
    sub-float/2addr p2, p1
    mul-float/2addr p2, p0
    add-float/2addr p1, p2
    invoke-static {{p1}}, Ljava/lang/Math;->round(F)I
    move-result p0
    return p0
.end method

.method public static mFloatFwd(IFF)F
    .locals 3
{fwd_max}
    int-to-float p0, p0
    div-float/2addr p0, v0
    sget v0, {owner}->fa:F
    cmpg-float v2, p0, v0
    if-gtz v2, :cond_0
    mul-float/2addr p0, p0
    goto :goto_0
    :cond_0
    sget v0, {owner}->fd:F
    sub-float/2addr p0, v0
    sget v0, {owner}->fb:F
    div-float/2addr p0, v0
{exp_call}
    sget v0, {owner}->fc:F
    add-float/2addr p0, v0
    :goto_0
    const/high16 v0, 0x41400000
    div-float/2addr p0, v0
    sub-float/2addr p2, p1
    mul-float/2addr p2, p0
    add-float/2addr p1, p2
    return p1
.end method

.method public static mIntInv(III)I
    .locals 0
    int-to-float p0, p0
    int-to-float p1, p1
    int-to-float p2, p2
    invoke-static {{p0, p1, p2}}, {owner}->mFloatInv(FFF)I
    move-result p0
    return p0
.end method

.method public static mFloatInv(FFF)I
    .locals {locals_inv}
    sub-float/2addr p0, p1
    sub-float/2addr p2, p1
    div-float/2addr p0, p2
    const/high16 p1, 0x41400000
    mul-float/2addr p0, p1
    const/high16 p1, 0x3f800000
    cmpg-float p1, p0, p1
    if-gtz p1, :cond_0
    sget p1, {owner}->fa:F
    mul-float/2addr p0, p1
    goto :goto_0
    :cond_0
    sget p1, {owner}->fb:F
    sget p2, {owner}->fc:F
    sub-float/2addr p0, p2
{log_call}
    mul-float/2addr p1, p0
    sget p0, {owner}->fd:F
    add-float/2addr p0, p1
    :goto_0
{inv_max}
    mul-float/2addr p0, p2
    invoke-static {{p0}}, Ljava/lang/Math;->round(F)I
    move-result p0
    return p0
.end method

.method public static fExp(F)F
    .locals 2
    float-to-double v0, p0
    invoke-static {{v0, v1}}, Ljava/lang/Math;->exp(D)D
    move-result-wide v0
    double-to-float p0, v0
    return p0
.end method

.method public static fLog(F)F
    .locals 2
    float-to-double v0, p0
    invoke-static {{v0, v1}}, Ljava/lang/Math;->log(D)D
    move-result-wide v0
    double-to-float p0, v0
    return p0
.end method
'''
        path.write_text(text, encoding='utf-8')
        return path

    def test_gamebooster_brightness_ota_renames_and_repeat(self):
        for mode, inline, owner, dex_dir, expected_dex in [
            ('const65535', False, 'Lcom/miui/common/utils/p;', 'smali_classes2', 'classes2.dex'),
            ('const16383', True, 'Lx9/z0;', 'smali_classes9', 'classes9.dex'),
            ('field', False, 'La1/b2;', 'smali_classes5', 'classes5.dex'),
        ]:
            with self.subTest(mode=mode, inline=inline):
                shutil.rmtree(self.root/'decoded', ignore_errors=True)
                shutil.rmtree(self.root/'session', ignore_errors=True)
                d = self.fixture('securitycenter')
                p = self._write_obfuscated_brightness_utils(d, owner=owner, dex_dir=dex_dir,
                                                            domain_mode=mode, inline_helpers=inline)
                first = patch_decoded.patch('securitycenter', d, self.root/'session', self.root/'report.json',
                                            require_gamebooster_brightness=True)
                self.assertEqual(first['status'], 'patched')
                self.assertIn(expected_dex, first['required_entries'])
                gb = first['details']['gamebooster_brightness']
                self.assertEqual(gb['class'], owner)
                self.assertEqual(sorted(gb['changed_methods']),
                                 ['mFloatFwd(IFF)F', 'mFloatInv(FFF)I', 'mIntFwd(III)I'])
                self.assertEqual(gb['preserved_int_delegators'], ['mIntInv(III)I'])
                # Simulate apktool rebuild/redecode: strip comments and rename labels
                s = p.read_text(encoding='utf-8')
                s = re.sub(r'(?m)^\s*#.*\n', '', s)
                s = s.replace(':linear_zero_span', ':cond_0').replace(':linear_clamp', ':goto_0').replace(':linear_minimum', ':cond_1')
                p.write_text(s, encoding='utf-8')
                before = self.bytes(d)
                second = patch_decoded.patch('securitycenter', d, self.root/'session', self.root/'report.json',
                                             require_gamebooster_brightness=True)
                self.assertEqual(second['status'], 'already-patched')
                self.assertEqual(second['details']['gamebooster_brightness']['status'], 'already-patched')
                self.assertEqual(before, self.bytes(d))

    def test_gamebooster_partial_patch_rejected_without_writes(self):
        d = self.fixture('securitycenter')
        p = self._write_obfuscated_brightness_utils(d)
        stock_txt = p.read_text(encoding='utf-8')
        patch_decoded.patch('securitycenter', d, self.root/'session', self.root/'report.json',
                            require_gamebooster_brightness=True)
        patched_txt = p.read_text(encoding='utf-8')
        # Revert only mFloatInv back to stock HLG -> partial patch must fail closed!
        m_stock = re.search(r'(?ms)^\.method public static mFloatInv\(FFF\)I\n.*?^\.end method', stock_txt)[0]
        partial_txt = re.sub(r'(?ms)^\.method public static mFloatInv\(FFF\)I\n.*?^\.end method', lambda _: m_stock, patched_txt)
        p.write_text(partial_txt, encoding='utf-8')
        before = self.bytes(d)
        with self.assertRaises(ValueError):
            patch_decoded.patch('securitycenter', d, self.root/'session', self.root/'report.json',
                                require_gamebooster_brightness=True)
        self.assertEqual(before, self.bytes(d))


if __name__ == '__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(DecodedTests))
    (HERE/'results.json').write_text(json.dumps({'tests':result.testsRun,'failures':len(result.failures),
        'errors':len(result.errors),'success':result.wasSuccessful()},indent=2)+'\n',encoding='utf-8')
    raise SystemExit(0 if result.wasSuccessful() else 1)
