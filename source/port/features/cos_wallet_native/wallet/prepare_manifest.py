from pathlib import Path
import difflib
import json
import shutil
import xml.etree.ElementTree as ET

PERMISSION='oplus.permission.OPLUS_COMPONENT_SAFE'
FRAMEWORK_PATH='/system/framework/cos-wallet/oplus-fwk.jar'

def patch_manifest(session,resources,report):
    session=Path(session);resources=Path(resources);report=Path(report);report.mkdir(parents=True,exist_ok=True)
    source=resources/'AndroidManifest.xml';before=source.read_text();root=ET.fromstring(before)
    android='{http://schemas.android.com/apk/res/android}'
    if root.get('package')!='com.finshell.wallet':raise RuntimeError('Permission owner is not FinShell')
    owners=[n for n in root.findall('permission') if n.get(android+'name')==PERMISSION]
    if len(owners)>1:raise RuntimeError('Duplicate broadcast permission declaration')
    if owners and owners[0].get(android+'protectionLevel')!='dangerous':raise RuntimeError('Conflicting permission protection')
    declaration='    <permission android:name="'+PERMISSION+'" android:protectionLevel="dangerous"/>\n'
    after=before
    if not owners:
        offset=after.index('>',after.index('<manifest'))+1
        after=after[:offset]+'\n'+declaration+after[offset:]
    app=root.find('application')
    if app is None:raise RuntimeError('Missing wallet application')
    # Only system-installed apps can request platform hidden APIs. The original LSP
    # uses BaseDexClassLoader.addDexPath; append preserves the app's own same-name classes.
    import re
    openings=list(re.finditer(r'<application\b[^>]*>',after))
    if len(openings)!=1:raise RuntimeError('Ambiguous application opening tag')
    opening=openings[0];text=opening.group()
    hidden=app.get(android+'usesNonSdkApi')
    if hidden not in (None,'true'):raise RuntimeError('Conflicting usesNonSdkApi setting')
    if hidden is None:
        after=after[:opening.start()]+text[:-1]+' android:usesNonSdkApi="true">'+after[opening.end():]
    ET.fromstring(after)
    # Resource decode belongs to the current APK. Full binary archive payload still preserves all unselected members.
    decoded=session/'decoded'
    shutil.copyfile(resources/'apktool.yml',decoded/'apktool.yml')
    shutil.copytree(resources/'res',decoded/'res',dirs_exist_ok=True)
    (decoded/'AndroidManifest.xml').write_text(after)
    for extra in ['resources.arsc','unknown/res']:
        path=decoded/extra
        if path.is_dir():shutil.rmtree(path)
        elif path.exists():path.unlink()
    entries=session/'changed.entries';selected=set(entries.read_text().splitlines()) if entries.exists() else set()
    if after!=before:selected.add('AndroidManifest.xml')
    entries.write_text('\n'.join(sorted(selected))+'\n')
    (report/'permission.patch').write_text(''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile='AndroidManifest.xml',tofile='AndroidManifest.xml')))
    return {'permission':PERMISSION,'protectionLevel':'dangerous','changed':after!=before,'version_unchanged':True,'framework_path':FRAMEWORK_PATH,'class_order':'wallet_then_appended_lsp_jar'}
