"""Extra package-local OneTrack event cutoffs; all four input methods excluded."""
from pathlib import Path
import json
from patch_profiles import Tree, require, PatchError, _manifest_package, _result
from patch_telemetry import make_plan
from privacy_ingress_support import normalize

VERSION=2
PROFILE='selected-onetrack'
STATE='.privacy-selected-onetrack-state.json'
ALLOWED={'com.miui.misightservice','com.xiaomi.aicr','com.xiaomi.market','com.miui.wmsvc','com.miui.packageinstaller'}
EXCLUDED_IMES={'com.baidu.input_mi','com.sohu.inputmethod.sogou.xiaomi','com.iflytek.inputmethod.miui','com.xiaomi.type'}

def build(tree):
    package=_manifest_package(tree.root)
    require(package in ALLOWED and package not in EXCLUDED_IMES,
            'Package is not in non-IME OneTrack scope')
    plan=make_plan(tree)
    methods=[tree.by_id[item['identity']] for item in plan.changes]
    catalog=json.loads(Path(__file__).with_name('selected_onetrack_contracts.json').read_text(encoding='utf-8'))
    require(catalog.get('schema')==2 and isinstance(catalog.get('variants'),dict),
            'OneTrack reviewed variant catalog missing')
    current=normalize(methods)
    identities=[method.identity for method in methods]
    candidates=[item for item in catalog['variants'].values() if item.get('package')==package
                and identities==item.get('methods') and current==item.get('contract')]
    require(len(candidates)==1,
            'Extra OneTrack public event methods changed behavior; review required')
    plan.notes=[
        'Stop declared public void OneTrack track*/adTrack and set isDisable true in explicitly selected non-IME APKs. '
        'These are package-local SDK methods, not a global network gate. All four input method packages are excluded. '
        'Original SDK initialization, automatic internal events, non-event APIs and historical private queues are not '
        'claimed absent; Analytics ingress/queue and dedicated producer stages provide separate coverage.'
    ]
    plan.witnesses=[]
    return plan

def apply(decoded):
    decoded=Path(decoded).resolve()
    package=_manifest_package(decoded)
    require(package in ALLOWED,'Package is not in non-IME OneTrack scope')
    tree=Tree(decoded)
    state_path=decoded/STATE
    require(not state_path.is_symlink(),'Unsafe OneTrack state path')
    if state_path.exists():
        try:
            state=json.loads(state_path.read_text(encoding='utf-8'))
        except (ValueError,OSError) as error:
            raise PatchError('Invalid OneTrack state: '+str(error)) from error
        require(isinstance(state,dict) and state.get('version')==VERSION and state.get('profile')==PROFILE and state.get('package')==package,
                'OneTrack state identity mismatch')
        saved=state.get('changes')
        require(isinstance(saved,list) and saved,'OneTrack method evidence missing')
        seen=set()
        for item in saved:
            require(isinstance(item,dict),'Invalid OneTrack method evidence')
            method=tree.by_id.get(item.get('identity'))
            require(method is not None and method.identity not in seen and method.text==item.get('after')
                    and method.path.relative_to(decoded).as_posix()==item.get('file'),
                    'Patched extra OneTrack method changed')
            seen.add(method.identity)
            require(isinstance(item.get('before'),str),'OneTrack original method evidence missing')
            tree.set_method_text(method,item['before'])
            require(method.identity==item['identity'],'OneTrack evidence public signature changed')
        plan=build(tree)
        require(plan.changes==saved and plan.notes==state.get('notes') and state.get('witnesses')==[],
                'OneTrack semantic replay differs')
        return _result(PROFILE,plan.changes,plan.notes,'already-patched-verified')
    plan=build(tree)
    edits={}
    for item in plan.changes:
        method=tree.by_id[item['identity']]
        require(not method.path.is_symlink(),'Unsafe OneTrack method path')
        edits.setdefault(method.path,[]).append((method.start,method.end,item['after']))
    for path,items in edits.items():
        text=tree.files[path]
        for start,end,after in sorted(items,reverse=True):
            text=text[:start]+after+text[end:]
        path.write_text(text,encoding='utf-8',newline='\n')
    state={'version':VERSION,'profile':PROFILE,'package':package,'changes':plan.changes,'notes':plan.notes,'witnesses':[]}
    state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return _result(PROFILE,plan.changes,plan.notes,'patched')
