import unittest
from patch import constant
from semantics import method_code

class SemanticTests(unittest.TestCase):
    def test_debug_renaming(self):
        left='.method public a()V\n.locals 1\n:before\n.line 8\nconst-string v0, "value"\ngoto :done\n:done\nreturn-void\n.end method'
        right=left.replace(':before',':cond_0').replace(':done',':cond_1').replace('.line 8','.line 19').replace('const-string ','const-string/jumbo ')
        self.assertEqual(method_code(left),method_code(right))
    def test_branch_drift(self):
        left='.method public a()V\n.locals 1\nconst/4 v0, 0x0\nif-eqz v0, :done\nconst/4 v0, 0x1\n:done\nreturn-void\n.end method'
        self.assertNotEqual(method_code(left),method_code(left.replace('if-eqz','if-nez')))
    def test_constant_repeat(self):
        body='.method public a()Z\n.locals 1\nconst/4 v0, 0x0\nreturn v0\n.end method'
        patched=constant(body,1)
        self.assertEqual(constant(patched,1),patched)
        self.assertEqual(constant(patched.replace('    const/4','    # debug\n    const/4'),1),patched.replace('    const/4','    # debug\n    const/4'))
    def test_catch_coalesce(self):
        left='.method public a()V\n.locals 1\n:a\ninvoke-static {}, La;->a()V\n:b\n.catchall {:a .. :b} :caught\nconst/4 v0, 0x0\n:c\ninvoke-static {}, La;->b()V\n:d\n.catchall {:c .. :d} :caught\nreturn-void\n:caught\nmove-exception v0\nreturn-void\n.end method'
        right=left.replace('.catchall {:a .. :b} :caught\n','').replace('.catchall {:c .. :d}', '.catchall {:a .. :d}')
        self.assertEqual(method_code(left),method_code(right))
        self.assertNotEqual(method_code(left),method_code(right.replace('invoke-static {}, La;->b()V','invoke-static {}, La;->c()V')))

if __name__=='__main__':unittest.main()
