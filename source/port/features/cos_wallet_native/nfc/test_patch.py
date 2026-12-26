import unittest,re,json
from pathlib import Path
import patch
from unittest.mock import patch as mock_patch
BASE=Path(__file__).resolve().parent
D=BASE/'build/current/session/decoded'
class SemanticTests(unittest.TestCase):
    def test_method_duplicate_rejected(self):
        body='.method public x()V\n .locals 0\n const-string v0, "anchor"\n return-void\n.end method'
        with self.assertRaises(RuntimeError):patch.method(body+'\n'+body,'x()V',['"anchor"'])
    def test_unknown_anchor_rejected(self):
        with self.assertRaises(RuntimeError):patch.method('.method public x()V\n return-void\n.end method','x()V',['"missing"'])
    def test_partial_callbacks_rejected(self):
        body='.method public x()V\n    .locals 0\n    invoke-static {}, '+patch.R+'->policyEvent()V\n    return-void\n    return-void\n.end method'
        with self.assertRaises(RuntimeError):patch.exits(body,'policyEvent()V')
    def test_comments_are_not_callbacks(self):
        body='.method public x()V\n    .locals 0\n    # '+patch.R+'->policyEvent()V\n    return-void\n.end method'
        result=patch.exits(body,'policyEvent()V')
        self.assertIn('invoke-static {}, '+patch.R+'->policyEvent()V',result)
    def test_current_api_contract(self):
        if not D.is_dir():
            self.skipTest('isolated build/current session fixture not pre-populated')
        self.assertEqual(patch.preflight(D)['iso_message'],22)
    def test_baksmali_roundtrip_no_member_changes(self):
        rt=BASE/'build/roundtrip.json'
        if not rt.is_file():
            self.skipTest('isolated roundtrip.json fixture not pre-populated')
        self.assertTrue(json.loads(rt.read_text())['roundtrip_idempotent'])
    def test_missing_runtime_api_rejected(self):
        if not D.is_dir():
            self.skipTest('isolated build/current session fixture not pre-populated')
        original=patch.file
        class Changed:
            def read_text(self):return original(D,'NfcService').read_text().replace('sendRFConfig([B[B)I','sendRFConfig([I[I)I')
        with mock_patch('patch.file',side_effect=lambda d,n: Changed() if n=='NfcService' else original(d,n)):
            with self.assertRaises(RuntimeError):patch.preflight(D)
    def test_callback_comments_ignored_with_return_value(self):
        body='.method public x(ILjava/lang/String;)I\n    .locals 1\n    # '+patch.R+'->tagPreferenceEvent(ILjava/lang/String;I)I\n    const/4 v0, 0x0\n    return v0\n.end method'
        result=patch.exits(body,'tagPreferenceEvent(ILjava/lang/String;I)I',[(1,'I'),(2,'L')],True)
        self.assertIn('invoke-static/range',result)
    def test_payload_is_private(self):
        hdir=BASE/'build/helpers/decoded'
        if not hdir.is_dir():
            self.skipTest('isolated helpers fixture not pre-populated')
        files=list(hdir.glob('smali*/**/*.smali'))
        self.assertGreater(len(files),10)
        for p in files:
            self.assertTrue(p.read_text().splitlines()[0].split()[-1].startswith('Llocal/mio/coloroswalletcompat/'))
            self.assertNotIn('Lde/robv/android/xposed/',p.read_text())
    def test_dynamic_lambda_locator_desugared_and_invoke_custom(self):
        import tempfile
        from semantic_guards import resolve_getters
        pred_body=(
            '    iget-object p0, p1, Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;->service:Landroid/nfc/cardemulation/ApduServiceInfo;\n'
            '    invoke-virtual {p0}, Landroid/nfc/cardemulation/ApduServiceInfo;->isOnHost()Z\n'
            '    move-result p0\n'
            '    iget-object p0, p1, Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;->service:Landroid/nfc/cardemulation/ApduServiceInfo;\n'
            '    invoke-virtual {p0}, Landroid/nfc/cardemulation/ApduServiceInfo;->getOffHostSecureElement()Ljava/lang/String;\n'
            '    move-result-object p0\n'
            '    const-string p1, "SIM"\n'
            '    invoke-virtual {p0, p1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z\n'
            '    move-result p0\n'
            '    return p0\n'
        )
        # 1. Desugared D8 class renumbered to Lambda9
        with tempfile.TemporaryDirectory() as tmp:
            pkg=Path(tmp)/'smali/com/android/nfc/cardemulation';pkg.mkdir(parents=True)
            (pkg/'RegisteredAidCache.smali').write_text(
                '.class public Lcom/android/nfc/cardemulation/RegisteredAidCache;\n.super Ljava/lang/Object;\n'
                '.method private resolve(Ljava/util/Collection;)V\n    .locals 2\n'
                '    invoke-interface {p1}, Ljava/util/Collection;->stream()Ljava/util/stream/Stream;\n'
                '    move-result-object v0\n'
                '    new-instance v1, Lcom/android/nfc/cardemulation/RegisteredAidCache$$ExternalSyntheticLambda9;\n'
                '    invoke-direct {v1}, Ljava/lang/Object;-><init>()V\n'
                '    invoke-interface {v0, v1}, Ljava/util/stream/Stream;->filter(Ljava/util/function/Predicate;)Ljava/util/stream/Stream;\n'
                '    return-void\n.end method\n'
            )
            (pkg/'RegisteredAidCache$$ExternalSyntheticLambda9.smali').write_text(
                '.class public final synthetic Lcom/android/nfc/cardemulation/RegisteredAidCache$$ExternalSyntheticLambda9;\n'
                '.super Ljava/lang/Object;\n.implements Ljava/util/function/Predicate;\n'
                '.method public final test(Ljava/lang/Object;)Z\n    .locals 1\n'+pred_body+'.end method\n'
            )
            resolved=resolve_getters(Path(tmp))
            self.assertIn(('cardemulation/RegisteredAidCache$$ExternalSyntheticLambda9','test(Ljava/lang/Object;)Z'),resolved)
        # 2. invoke-custom LambdaMetafactory bootstrap handle
        with tempfile.TemporaryDirectory() as tmp:
            pkg=Path(tmp)/'smali/com/android/nfc/cardemulation';pkg.mkdir(parents=True)
            (pkg/'RegisteredAidCache.smali').write_text(
                '.class public Lcom/android/nfc/cardemulation/RegisteredAidCache;\n.super Ljava/lang/Object;\n'
                '.method private resolve(Ljava/util/Collection;)V\n    .locals 2\n'
                '    invoke-interface {p1}, Ljava/util/Collection;->stream()Ljava/util/stream/Stream;\n'
                '    move-result-object v0\n'
                '    invoke-custom {}, call_site_0("test", ()Ljava/util/function/Predicate;, (Ljava/lang/Object;)Z, invoke-static@Lcom/android/nfc/cardemulation/RegisteredAidCache;->lambda$resolve$0(Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;)Z, (Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;)Z)@Ljava/lang/invoke/LambdaMetafactory;->metafactory(Ljava/lang/invoke/MethodHandles$Lookup;Ljava/lang/String;Ljava/lang/invoke/MethodType;Ljava/lang/invoke/MethodType;Ljava/lang/invoke/MethodHandle;Ljava/lang/invoke/MethodType;)Ljava/lang/invoke/CallSite;\n'
                '    move-result-object v1\n'
                '    invoke-interface {v0, v1}, Ljava/util/stream/Stream;->filter(Ljava/util/function/Predicate;)Ljava/util/stream/Stream;\n'
                '    return-void\n.end method\n'
                '.method static synthetic lambda$resolve$0(Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;)Z\n    .locals 1\n'
                +pred_body.replace('p1','p0')+'.end method\n'
            )
            resolved=resolve_getters(Path(tmp))
            self.assertIn(('cardemulation/RegisteredAidCache','lambda$resolve$0(Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;)Z'),resolved)

class CorruptionTests(unittest.TestCase):
    ROOT=BASE/'build/final-roundtrip/session/decoded'
    def setUp(self):
        if not self.ROOT.is_dir():
            self.skipTest('isolated final-roundtrip session fixture not pre-populated')
    def body(self,owner,signature):return patch.method(patch.file(self.ROOT,owner).read_text(),signature,[]).group()
    def test_method_comment_cannot_supply_anchor(self):
        body='.method public x()V\n    .locals 0\n    # "anchor"\n    return-void\n.end method'
        with self.assertRaises(RuntimeError):patch.method(body,'x()V',['"anchor"'])
    def test_inline_aid_register_corruption_rejected(self):
        from semantic_guards import inline_aid
        b=self.body('cardemulation/RegisteredAidCache','updateRoutingLocked(ZZ)I')
        b=re.sub(r'invoke-static/range \{v2 \.\. v2\}, '+re.escape(patch.R)+r'->aidReady', 'invoke-static/range {v3 .. v3}, '+patch.R+'->aidReady',b)
        with self.assertRaises(RuntimeError):inline_aid(b)
    def test_inline_aid_moved_call_rejected(self):
        from semantic_guards import inline_aid
        b=self.body('cardemulation/RegisteredAidCache','updateRoutingLocked(ZZ)I')
        call=re.search(r'    invoke-static[^\n]+NfcRuntime;->aidReady[^\n]+\n',b).group();b=b.replace(call,'',1);b=b.replace('.end method',call+'.end method')
        with self.assertRaises(RuntimeError):inline_aid(b)
    def test_parsed_apdu_register_corruption_rejected(self):
        from semantic_guards import parsed_apdu,CONSTRUCTORS
        key=next(iter(CONSTRUCTORS));b=self.body(*key)
        b=b.replace('invoke-static/range {v18 .. v18}, '+patch.R+'->parsedApdu','invoke-static/range {v19 .. v19}, '+patch.R+'->parsedApdu')
        with self.assertRaises(RuntimeError):parsed_apdu(b,CONSTRUCTORS[key])
    def test_parsed_apdu_duplicate_rejected(self):
        from semantic_guards import parsed_apdu,CONSTRUCTORS
        key=next(iter(CONSTRUCTORS));b=self.body(*key)
        call=re.search(r'    invoke-static[^\n]+NfcRuntime;->parsedApdu[^\n]+\n',b).group();b=b.replace(call,call+call,1)
        with self.assertRaises(RuntimeError):parsed_apdu(b,CONSTRUCTORS[key])
    def test_offhost_missing_rejected(self):
        from semantic_guards import offhost
        b=self.body('cardemulation/RegisteredAidCache','generateServiceMapLocked(Ljava/util/List;)V')
        b=re.sub(r'    invoke-static[^\n]+NfcRuntime;->offHost[^\n]+\n','',b)
        with self.assertRaises(RuntimeError):offhost(b,1)
    def test_offhost_receiver_corruption_rejected(self):
        from semantic_guards import offhost
        b=self.body('cardemulation/RegisteredAidCache','generateServiceMapLocked(Ljava/util/List;)V')
        b=b.replace('invoke-static {v7}, '+patch.R+'->offHost','invoke-static {v9}, '+patch.R+'->offHost')
        with self.assertRaises(RuntimeError):offhost(b,1)
    def test_offhost_prototype_corruption_rejected(self):
        from semantic_guards import offhost
        b=self.body('cardemulation/RegisteredAidCache','generateServiceMapLocked(Ljava/util/List;)V').replace('offHost(Ljava/lang/Object;)Ljava/lang/String;','offHost(Ljava/lang/String;)Ljava/lang/String;')
        with self.assertRaises(RuntimeError):offhost(b,1)
    def test_offhost_extra_call_rejected(self):
        from semantic_guards import offhost
        b=self.body('cardemulation/RegisteredAidCache','generateServiceMapLocked(Ljava/util/List;)V');call=re.search(r'    invoke-static[^\n]+NfcRuntime;->offHost[^\n]+\n',b).group();b=b.replace(call,call+call,1)
        with self.assertRaises(RuntimeError):offhost(b,1)
    def test_exit_argument_corruption_rejected(self):
        b=self.body('NfcApplication','onCreate()V').replace('move-object/from16 v20, p0','move-object/from16 v20, p1')
        with self.assertRaises(RuntimeError):patch.exits(b,'applicationReady(Landroid/content/Context;)V',[(0,'L')])
    def test_bad_layout_fails_before_record(self):
        victim=patch.file(self.ROOT,'cardemulation/RegisteredAidCache');read=Path.read_text
        def corrupted(p,*a,**kw):
            text=read(p,*a,**kw)
            if p==victim:text=text.replace('invoke-static {v7}, '+patch.R+'->offHost','invoke-static {v9}, '+patch.R+'->offHost')
            return text
        import tempfile
        with tempfile.TemporaryDirectory(dir=BASE/'build') as tmp, mock_patch.object(Path,'read_text',corrupted),mock_patch('patch.record') as record,mock_patch('patch.install_helpers') as install:
            with self.assertRaises(RuntimeError):patch.patch(self.ROOT.parent,BASE/'build/final/helpers/decoded',Path(tmp)/'report')
            record.assert_not_called();install.assert_not_called()

if __name__=='__main__':unittest.main()
