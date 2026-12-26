"""Real smali mutations exercise lifecycle recognition and refusal boundaries."""
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('lifecycle_semantic_under_test', MODULE / 'patch_bluetooth_lifecycle.py')
patcher = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = patcher
spec.loader.exec_module(patcher)

ADAPTER = '''.class public Lcom/android/bluetooth/btservice/AdapterService;
.super Ljava/lang/Object;

.method private initialize()V
    .locals 2
    const-string v1, "bluetooth_jni"
    invoke-static {v1}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V
    const-string v0, "unrelated"
    invoke-static {v0}, Landroid/util/Log;->i(Ljava/lang/String;)I
    return-void
.end method
'''
CODEC = '''.class public Lcom/android/bluetooth/a2dp/CodecOwner;
.super Ljava/lang/Object;
.field public SOURCE_CODEC_TYPE_LHDCV5:I

.method public constructor <init>()V
    .locals 3
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    const/16 v1, 0x13
    iput v1, p0, Lcom/android/bluetooth/a2dp/CodecOwner;->SOURCE_CODEC_TYPE_LHDCV5:I
    return-void
.end method
'''


class LifecycleSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='lhdc-lifecycle-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.decoded = self.root / 'decoded'
        self.adapter = self.write('smali_classes4/' + patcher.CLASS + '.smali', ADAPTER)
        self.codec = self.write('smali_classes2/com/android/bluetooth/a2dp/CodecOwner.smali', CODEC)
        self.report = self.root / 'report.json'

    def write(self, relative, content):
        path = self.decoded / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def run_patch(self):
        return patcher.patch(self.decoded, self.report)

    def refuse_unchanged(self):
        before = {p.relative_to(self.decoded): p.read_bytes() for p in self.decoded.rglob('*.smali')}
        self.report.write_text('previous report', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.run_patch()
        after = {p.relative_to(self.decoded): p.read_bytes() for p in self.decoded.rglob('*.smali')}
        self.assertEqual(before, after)
        self.assertEqual(self.report.read_text(), 'previous report')

    def helper(self):
        return self.decoded / 'smali_classes4' / (patcher.HELPER + '.smali')

    def test_current_dex_discovery_and_repeat_no_write(self):
        self.assertEqual(self.run_patch(), 'classes4.dex')
        report = json.loads(self.report.read_text())
        self.assertEqual(report['changed_entries'], ['classes4.dex'])
        self.assertEqual(report['codec_id'], 19)
        self.assertIn('"unrelated"', self.adapter.read_text())
        before = [(p, p.stat().st_mtime_ns, p.read_bytes()) for p in (self.adapter, self.helper())]
        self.run_patch()
        self.assertEqual(json.loads(self.report.read_text())['changed_entries'], [])
        for p, modified, data in before:
            self.assertEqual(p.stat().st_mtime_ns, modified)
            self.assertEqual(p.read_bytes(), data)

    def test_owned_helper_in_different_dex_is_preserved(self):
        self.run_patch()
        destination = self.decoded / 'smali_classes7' / (patcher.HELPER + '.smali')
        destination.parent.mkdir(parents=True)
        shutil.move(self.helper(), destination)
        modified = destination.stat().st_mtime_ns
        self.run_patch()
        result = json.loads(self.report.read_text())
        self.assertEqual(result['helper_dex'], 'classes7.dex')
        self.assertEqual(result['changed_entries'], [])
        self.assertFalse(self.helper().exists())
        self.assertEqual(destination.stat().st_mtime_ns, modified)

    def test_source_debug_labels_and_method_order_are_immaterial(self):
        self.run_patch()
        source = self.helper().read_text()
        source = source.replace(':try_start', ':try_start_1').replace(':try_end', ':try_end_2').replace(':error', ':catch_0').replace(':done', ':cond_5')
        source = source.replace('    .locals 3', '    .registers 3\n    .line 6')
        source = source.replace('    const/16 v0, 0x13', '    const v0, 19')
        methods = list(patcher.METHOD.finditer(source))
        native, install = methods
        source = source[:native.start()] + install[0] + '\n' + native[0] + '\n'
        source = source.replace('.super Ljava/lang/Object;', '.super Ljava/lang/Object;\n.source "SourceFile"')
        self.helper().write_text(source)
        self.run_patch()
        self.assertEqual(json.loads(self.report.read_text())['status'], 'already_patched')

    def test_debug_lines_between_load_pair_are_accepted(self):
        self.adapter.write_text(ADAPTER.replace('    invoke-static {v1}', '    .line 4\n    # current source position\n    invoke-static {v1}', 1))
        self.run_patch()

    def test_apktool_jumbo_helper_string_is_equivalent(self):
        self.run_patch()
        self.helper().write_text(self.helper().read_text().replace('const-string v0, "rom_lhdc"', 'const-string/jumbo v0, "rom_lhdc"'))
        self.run_patch()
        self.assertEqual(json.loads(self.report.read_text())['changed_entries'], [])

    def test_jni_load_after_return_refuses(self):
        self.adapter.write_text(ADAPTER.replace('    const-string v1', '    return-void\n    const-string v1', 1))
        self.refuse_unchanged()

    def test_jni_load_after_throw_refuses(self):
        self.adapter.write_text(ADAPTER.replace('    const-string v1', '    const/4 v0, 0x0\n    throw v0\n    const-string v1', 1))
        self.refuse_unchanged()

    def test_jni_load_bypassed_by_goto_refuses(self):
        source = ADAPTER.replace('    const-string v1', '    goto :done\n    const-string v1', 1)
        self.adapter.write_text(source.replace('    return-void', '    :done\n    return-void'))
        self.refuse_unchanged()

    def test_current_conditional_jni_load_edge_is_reachable(self):
        source = ADAPTER.replace('    const-string v1', '    const/4 v0, 0x0\n    if-eqz v0, :load\n    goto :done\n    :load\n    const-string v1', 1)
        self.adapter.write_text(source.replace('    return-void', '    :done\n    return-void'))
        self.run_patch()

    def test_no_jni_load_refuses_before_writes(self):
        self.adapter.write_text(ADAPTER.replace('"bluetooth_jni"', '"different"'))
        self.refuse_unchanged()

    def test_two_jni_load_edges_refuse(self):
        edge = '    const-string v1, "bluetooth_jni"\n    invoke-static {v1}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V\n'
        self.adapter.write_text(ADAPTER.replace('    return-void', edge + '    return-void'))
        self.refuse_unchanged()

    def test_jni_argument_overwrite_refuses(self):
        self.adapter.write_text(ADAPTER.replace('    invoke-static {v1}', '    const-string v1, "another"\n    invoke-static {v1}', 1))
        self.refuse_unchanged()

    def test_isolated_marker_refuses(self):
        self.adapter.write_text(ADAPTER.replace('    return-void', '    invoke-static {}, ' + patcher.MARKER + '\n    return-void'))
        self.refuse_unchanged()

    def test_marker_string_is_not_owned_edge(self):
        self.adapter.write_text(ADAPTER.replace('    return-void', '    const-string v0, "' + patcher.MARKER + '"\n    return-void'))
        self.refuse_unchanged()

    def test_unknown_helper_reference_is_not_accepted(self):
        self.adapter.write_text(ADAPTER.replace('    return-void', '    invoke-static {}, L' + patcher.HELPER + ';->another()V\n    return-void'))
        self.refuse_unchanged()

    def test_helper_without_call_refuses(self):
        self.write('smali_classes4/' + patcher.HELPER + '.smali', patcher.helper_source(19))
        self.refuse_unchanged()

    def test_call_without_helper_refuses(self):
        self.run_patch()
        self.helper().unlink()
        self.refuse_unchanged()

    def test_unknown_reserved_file_is_not_overwritten(self):
        self.write('smali_classes4/' + patcher.HELPER + '.smali', '.class public Lother/Class;\n.super Ljava/lang/Object;\n')
        self.refuse_unchanged()

    def test_duplicate_helper_classes_across_dex_refuse(self):
        self.run_patch()
        self.write('smali_classes7/' + patcher.HELPER + '.smali', self.helper().read_text())
        self.refuse_unchanged()

    def test_duplicate_adapter_class_refuses(self):
        self.write('smali_classes7/' + patcher.CLASS + '.smali', ADAPTER)
        self.refuse_unchanged()

    def test_helper_mutations_refuse_without_source_write(self):
        self.run_patch()
        original = self.helper().read_text()
        mutations = [
            original.replace('nativeInstall(I)I', 'nativeInstall(J)I'),
            original.replace('if-gtz v0', 'if-eqz v0'),
            original.replace('Ljava/lang/LinkageError;', 'Ljava/lang/Throwable;'),
            original.replace('{:try_start .. :try_end} :error', '{:try_start .. :done} :error'),
            original.replace('"rom_lhdc"', '"unrecognized_lhdc"'),
            original.replace('const/16 v0, 0x13', 'const/16 v0, 0x14'),
        ]
        for content in mutations:
            with self.subTest(content=content):
                self.helper().write_text(content)
                self.refuse_unchanged()
        self.helper().write_text(original)

    def test_current_integer_move_provenance(self):
        self.codec.write_text(CODEC.replace('    iput v1', '    move v2, v1\n    iput v2'))
        self.run_patch()

    def test_register_overwrite_kills_integer_provenance(self):
        self.codec.write_text(CODEC.replace('    iput v1', '    iget v1, p0, Lcom/android/bluetooth/a2dp/CodecOwner;->other:I\n    iput v1'))
        self.refuse_unchanged()

    def test_object_move_cannot_prove_integer_store(self):
        self.codec.write_text(CODEC.replace('    iput v1', '    move-object v2, v1\n    iput v2'))
        self.refuse_unchanged()

    def test_integer_move_cannot_prove_this_receiver(self):
        self.codec.write_text(CODEC.replace('    iput v1, p0', '    move v2, p0\n    iput v1, v2'))
        self.refuse_unchanged()

    def test_move_result_kills_integer_provenance(self):
        self.codec.write_text(CODEC.replace('    iput v1', '    invoke-static {}, Lother/Class;->value()I\n    move-result v1\n    iput v1'))
        self.refuse_unchanged()

    def test_parameter_alias_overwrite_kills_this_provenance(self):
        self.codec.write_text(CODEC.replace('    iput v1', '    const/4 v3, 0x0\n    iput v1'))
        self.refuse_unchanged()

    def test_p0_register_alias_accepts_proven_this(self):
        self.codec.write_text(CODEC.replace('iput v1, p0', 'iput v1, v3'))
        self.run_patch()

    def test_conflicting_current_codec_ids_refuse(self):
        other = CODEC.replace('CodecOwner', 'OtherCodecOwner').replace('0x13', '0x14')
        self.write('smali_classes7/com/android/bluetooth/a2dp/OtherCodecOwner.smali', other)
        self.refuse_unchanged()

    def test_control_flow_gap_kills_unproven_id(self):
        self.codec.write_text(CODEC.replace('    iput v1', '    goto :join\n    :join\n    iput v1'))
        self.refuse_unchanged()

    def test_codec_store_after_return_refuses(self):
        self.codec.write_text(CODEC.replace('    const/16 v1', '    return-void\n    const/16 v1', 1))
        self.refuse_unchanged()

    def test_codec_store_after_throw_refuses(self):
        self.codec.write_text(CODEC.replace('    const/16 v1', '    const/4 v0, 0x0\n    throw v0\n    const/16 v1', 1))
        self.refuse_unchanged()

    def test_codec_store_bypassed_by_goto_refuses(self):
        source = CODEC.replace('    const/16 v1', '    goto :done\n    const/16 v1', 1)
        self.codec.write_text(source.replace('    return-void', '    :done\n    return-void'))
        self.refuse_unchanged()


if __name__ == '__main__':
    unittest.main()
