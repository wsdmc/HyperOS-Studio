"""Isolated integration checks. Never modifies the source ROM or port checkout.

Fixtures are tiny APK-shaped ZIPs with copied manifest bytes; fake builders are
used only for registry/failure tests. --actual-source separately runs the real
upstream build, installation helper and a complete idempotent second invocation.
"""
import argparse
import contextlib
import json
import os
import shutil
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile, BadZipFile

import build_project as bp


def expect_error(results, name, fn, contains=None):
    try:
        fn()
    except bp.READ_ERRORS as error:
        if contains and contains not in str(error):
            raise AssertionError(f'{name}: unexpected error: {error}') from error
        results.append({'test': name, 'status': 'passed', 'error': str(error)})
    else:
        raise AssertionError(name + ': unsafe operation accepted')


def fixture_apk(path, manifest):
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, 'w') as archive:
        archive.writestr('AndroidManifest.xml', manifest)
        archive.writestr('classes.dex', b'fixture-not-executed')


def discovery_symlink_tests(root, manifest):
    results = []
    root.mkdir(parents=True)
    configs = json.loads((bp.HERE/'profiles.json').read_text(encoding='utf-8'))['profiles']
    project = root/'rom-project'
    known = project/configs['analytics']['paths'][0]
    fixture_apk(known, manifest)
    outside = root/'outside'
    outside.mkdir()
    fixture_apk(outside/'same-package.apk', manifest)
    system = project/'system'
    system.mkdir()
    (system/'vendor').symlink_to(outside, target_is_directory=True)
    (system/'product').symlink_to(project/'product', target_is_directory=True)
    (system/'bin').symlink_to(root/'missing-bin', target_is_directory=True)
    (system/'unrelated.apk').symlink_to(outside/'same-package.apk')
    (system/'dangling.apk').symlink_to(root/'missing.apk')
    (project/'system_ext').symlink_to(outside, target_is_directory=True)
    original_info = bp.apk_info
    inspected = []
    try:
        def checked_info(path):
            inspected.append(path)
            assert path == known, 'Unrelated symlink was followed: ' + str(path)
            return original_info(path)
        bp.apk_info = checked_info
        found = bp.discover(project.resolve(), ['analytics'], configs)
    finally:
        bp.apk_info = original_info
    assert [path for path,_ in found['analytics']] == [known]
    assert inspected == [known]
    results.append({'test':'rom-unrelated-directory-and-apk-symlinks-pruned',
                    'status':'passed','apk_files_inspected':1,'duplicate_link_targets_not_followed':True})
    for label, destination in [('existing-parent', outside), ('dangling-parent', root/'missing-target-parent')]:
        escaped = root/label
        escaped.mkdir()
        (escaped/'product').symlink_to(destination, target_is_directory=True)
        expect_error(results, 'known-target-'+label+'-symlink-rejected',
                     lambda:bp.discover(escaped.resolve(), ['analytics'], configs), 'symlink')
    leaf_project = root/'leaf-target'
    leaf = leaf_project/configs['analytics']['paths'][0]
    leaf.parent.mkdir(parents=True)
    leaf.symlink_to(outside/'same-package.apk')
    expect_error(results, 'known-target-leaf-symlink-rejected',
                 lambda:bp.discover(leaf_project.resolve(), ['analytics'], configs), 'symlink')
    return results


def fixture_tests(root, port, manifests):
    results = []
    root.mkdir(parents=True)
    project, record = root/'project', root/'record'
    configs = json.loads((bp.HERE/'profiles.json').read_text(encoding='utf-8'))['profiles']
    paths = {}
    for profile in ('analytics', 'systemhelper'):
        paths[profile] = project/configs[profile]['paths'][0]
        fixture_apk(paths[profile], manifests[profile])
    args = SimpleNamespace(project=project, port=port, record=record,
                           apktool=root/'unused.jar', zipalign=root/'unused-zipalign',
                           profiles='analytics,systemhelper', install=False)
    real_run = bp.subprocess.run
    build_count = []

    def fake_builder(command, **kwargs):
        profile, source, work = command[3], Path(command[4]), Path(command[5])
        build_count.append(profile)
        (work/'session').mkdir(parents=True)
        shutil.copyfile(source, work/'session/original.archive')
        candidate = work/'candidate.apk'
        candidate.write_bytes(source.read_bytes() + b'\nfixture-patched\n')
        (work/'verification.json').write_text(json.dumps({'status':'static-contract-passed','actual':bp.apk_info(candidate)}),encoding='utf-8')
        (work/'patch-result.json').write_text('{}',encoding='utf-8')
        return SimpleNamespace(returncode=0)

    bp.subprocess.run = fake_builder
    try:
        first = bp.execute(args)
        for item in first['items']:
            shutil.copyfile(item['candidate'],item['target'])
        args.profiles = 'analytics'
        second = bp.execute(args)
        assert len(second['registry']) == 2
        args.profiles = 'analytics,systemhelper'
        third = bp.execute(args)
        assert build_count == ['analytics','systemhelper']
        assert all(item['status']=='already-patched-exact-artifact-match' for item in third['items'])
        results.append({'test':'all-subset-all-registry-idempotence','status':'passed','build_count':len(build_count)})
        with bp.project_record_lock(project.resolve(),record.resolve()):
            expect_error(results,'concurrent-record-lock',lambda:bp.execute(args),'Another privacy')
        other = root/'other-project'
        other.mkdir()
        args.project=other
        expect_error(results,'cross-project-record-reuse',lambda:bp.execute(args),'different project')
        args.project=project
    finally:
        bp.subprocess.run=real_run

    # Install drift preflight must fail before calling any replacement helper.
    first_item=first['items'][0]
    source=Path(first_item['input_snapshot'])
    target=Path(first_item['target'])
    target.write_bytes(source.read_bytes()+b'concurrent-change')
    expect_error(results,'whole-set-input-drift',lambda:bp.check_install_item(first_item,project.resolve(),record.resolve(),False),'Source APK changed')
    target.write_bytes(source.read_bytes())
    bp.check_install_item(first_item,project.resolve(),record.resolve(),False)
    target.write_bytes(source.read_bytes()+b'changed-after-whole-preflight')
    expect_error(results,'per-item-input-drift',lambda:bp.check_install_item(first_item,project.resolve(),record.resolve(),False),'Source APK changed')
    escaped=dict(first_item,relative_path='../outside.apk')
    expect_error(results,'relative-target-escape',lambda:bp.check_install_item(escaped,project.resolve(),record.resolve(),False),'Unsafe relative')

    bad=root/'bad-project'
    known=bad/configs['analytics']['paths'][0]
    known.parent.mkdir(parents=True)
    known.write_bytes(b'')
    expect_error(results,'known-target-empty-apk',lambda:bp.discover(bad.resolve(),['analytics'],configs),'empty')
    known.write_bytes(b'broken-zip')
    expect_error(results,'known-target-badzip',lambda:bp.discover(bad.resolve(),['analytics'],configs),'cannot be read')
    fixture_apk(known,manifests['analytics'])
    actual_info=bp.apk_info
    try:
        def malformed(_):raise struct.error('truncated binary XML fixture')
        bp.apk_info=malformed
        expect_error(results,'known-target-struct-error',lambda:bp.discover(bad.resolve(),['analytics'],configs),'cannot be read')
    finally:bp.apk_info=actual_info
    outside=root/'outside.apk'
    fixture_apk(outside,manifests['analytics'])
    known.unlink()
    known.symlink_to(outside)
    expect_error(results,'known-target-symlink-escape',lambda:bp.discover(bad.resolve(),['analytics'],configs),'symlink')
    return results


def actual_tests(root, port, source, apktool, zipalign):
    root.mkdir(parents=True)
    project,record=root/'project',root/'record'
    target=project/'product/app/AnalyticsCore/AnalyticsCore.apk'
    target.parent.mkdir(parents=True)
    shutil.copy2(source,target)
    mode=0o640
    target.chmod(mode)
    xattr=False
    try:
        os.setxattr(target,'user.privacy.integration',b'preserve-original-metadata')
        xattr=True
    except (AttributeError,OSError):
        pass
    before=target.stat()
    args=SimpleNamespace(project=project,port=port,record=record,apktool=apktool,
                         zipalign=zipalign,profiles='analytics',install=True)
    first=bp.execute(args)
    assert first['status']=='project-apk-replacements-completed'
    item=first['items'][0]
    assert item['patched']['versionCode']==2147483647
    assert bp.same_bytes(source,Path(item['input_snapshot']))
    assert bp.same_bytes(target,Path(item['candidate']))
    after=target.stat()
    # DrvFS without metadata may ignore chmod; compare the actual source mode,
    # and disclose whether the requested restrictive mode could be exercised.
    assert (after.st_mode&0o7777)==(before.st_mode&0o7777)
    assert (after.st_uid,after.st_gid)==(before.st_uid,before.st_gid)
    assert after.st_mtime_ns==before.st_mtime_ns
    if xattr:assert os.getxattr(target,'user.privacy.integration')==b'preserve-original-metadata'
    second=bp.execute(args)
    assert second['items'][0]['status']=='already-patched-exact-artifact-match'
    assert not second['installed_profiles']
    return [{'test':'actual-upstream-analytics-build-install','status':'passed',
             'verification':item['verification'],'versionCode':2147483647,
             'original_input_bytes_unchanged':True,'mode_owner_mtime_preserved':True,
             'requested_mode_supported':(before.st_mode&0o7777)==mode,
             'xattr_supported_and_preserved':xattr},
            {'test':'actual-second-complete-invocation-idempotence','status':'passed',
             'status_detail':second['items'][0]['status'],'new_replacements':0}]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--port',type=Path,required=True)
    parser.add_argument('--analytics-source',type=Path,required=True)
    parser.add_argument('--systemhelper-source',type=Path,required=True)
    parser.add_argument('--apktool',type=Path)
    parser.add_argument('--zipalign',type=Path)
    parser.add_argument('--actual',action='store_true')
    parser.add_argument('--discovery-only',action='store_true',help='Run only the narrow ROM symlink discovery fixtures')
    args=parser.parse_args()
    root=args.root.resolve()
    if root.exists():parser.error('Refuse to reuse test directory')
    root.mkdir(parents=True)
    result={'status':'running','tests':[],'target_code_executed':False,'digests_computed':False}
    try:
        manifests={}
        for key,path in [('analytics',args.analytics_source),('systemhelper',args.systemhelper_source)]:
            with ZipFile(path) as archive:manifests[key]=archive.read('AndroidManifest.xml')
        if args.discovery_only:
            if args.actual:parser.error('--discovery-only and --actual are mutually exclusive')
            result['tests']+=discovery_symlink_tests(root/'discovery',manifests['analytics'])
        else:
            result['tests']+=fixture_tests(root/'fixtures',args.port.resolve(),manifests)
        if args.actual:
            if args.apktool is None or args.zipalign is None:parser.error('--actual needs both host tools')
            result['tests']+=actual_tests(root/'actual',args.port.resolve(),args.analytics_source.resolve(),args.apktool.resolve(),args.zipalign.resolve())
        result['status']='passed'
    except Exception as error:
        result['status']='failed'
        result['error']=str(error)
        raise
    finally:
        bp.atomic_json(root/'RESULT.json',result)
        print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':main()
