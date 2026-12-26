"""Evidence-guided conflicts: resolved stale paths and strict unknown failures."""
from pathlib import Path
import importlib.util,tempfile,json
spec=importlib.util.spec_from_file_location('reconcile',Path(__file__).with_name('reconcile_file_contexts.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def run():
    cases=[]
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp);project=root/'project';base=root/'base'
        (project/'odm/bin').mkdir(parents=True);(base/'vendor/etc/selinux').mkdir(parents=True)
        source=base/'vendor/etc/selinux/vendor_file_contexts'
        source.write_text('/odm/bin/tool\\.axf u:object_r:correct_exec:s0\n')
        meta=root/'metadata';meta.write_text('')
        text='# retained\n/odm/bin/tool.axf u:object_r:old_exec:s0\n/odm/bin/tool\\.axf u:object_r:correct_exec:s0\n'
        report={};out=m.reconcile_file_context_conflicts(text,project,base,[meta],report)
        assert out=='# retained\n/odm/bin/tool\\.axf u:object_r:correct_exec:s0\n'
        assert len(report['resolved'])==1
        assert m.reconcile_file_context_conflicts(out,project,base,[meta],{})==out
        cases.append('absent stale path resolves from unique base; original expression/comment; idempotent')
        target=project/'odm/bin/tool.axf';target.touch()
        meta.write_text('/odm/bin/tool.axf u:object_r:correct_exec:s0\n')
        assert m.reconcile_file_context_conflicts(text,project,base,[meta],{})==out
        cases.append('existing file requires packing metadata and base agreement')
        meta.write_text('/odm/bin/tool.axf u:object_r:old_exec:s0\n')
        try:m.reconcile_file_context_conflicts(text,project,base,[meta],{})
        except m.ReconcileError:pass
        else:raise AssertionError('contradictory metadata accepted')
        cases.append('contradictory metadata rejected')
        target.unlink();meta.write_text('')
        source.write_text('/odm/bin/tool.axf u:object_r:correct_exec:s0\n/odm/bin/tool.axf u:object_r:old_exec:s0\n')
        try:m.reconcile_file_context_conflicts(text,project,base,[meta],{})
        except m.ReconcileError:pass
        else:raise AssertionError('ambiguous base accepted')
        cases.append('ambiguous base rejected')
        for key in ('/odm/../outside','/odm/bin/.*'):
            bad=key+' u:object_r:one:s0\n'+key+' u:object_r:two:s0\n'
            try:m.reconcile_file_context_conflicts(bad,project,base,[meta],{})
            except m.ReconcileError:pass
            else:raise AssertionError('unsafe selector accepted')
        cases.append('path traversal and broad regex rejected')
        link=project/'odm/bin/link';link.symlink_to(root,target_is_directory=True)
        try:m.concrete_path(project,'/odm/bin/link/file')
        except m.ReconcileError:pass
        else:raise AssertionError('parent symlink accepted')
        cases.append('parent symlink rejected')
    return cases
if __name__=='__main__':print(json.dumps(run(),indent=2))
