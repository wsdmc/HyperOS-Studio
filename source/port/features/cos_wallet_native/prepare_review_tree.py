"""Create a selective test fixture, never a complete ROM snapshot."""
from pathlib import Path
import argparse,json,shutil
from support import metadata_paths,safe

CARRIERS=['system/system/app/XMNfcNci/XMNfcNci.apk','system/system/app/SecureElement/SecureElement.apk',
'product/app/MITSMClient/MITSMClient.apk','system/system/framework/services.jar','system/system/framework/framework.jar',
'system_ext/priv-app/Settings/Settings.apk','system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk',
'system_ext/framework/miui-services.jar','system_ext/framework/miui-framework.jar','system/system/framework/framework-res.apk']

def prepare(port,source,destination):
    source=Path(source).resolve(strict=True);destination=Path(destination).resolve()
    if destination.exists():raise ValueError('Selective review tree must be new')
    if destination.is_relative_to(source):raise ValueError('Review fixture must be outside source')
    destination.mkdir(parents=True)
    for part in ['system','system_ext','product','vendor','odm']:(destination/part).mkdir()
    selected=set(CARRIERS)
    for base in ['system/system','system_ext','product','vendor','odm']:
        for folder in ['etc/selinux','etc/permissions','etc/default-permissions']:
            p=source/base/folder
            if p.is_dir():selected.update(x.relative_to(source).as_posix() for x in p.rglob('*') if x.is_file() and not x.is_symlink())
        for rel in [base+'/build.prop',base+'/etc/build.prop']:
            if (source/rel).is_file():selected.add(rel)
    for part,pair in metadata_paths(port,source).items():selected.update(p.relative_to(source).as_posix() for p in pair)
    for rel in sorted(selected):
        path=safe(source,rel,True);target=destination/rel;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,target);target.chmod(path.stat().st_mode&0o777)
    (destination/'system/system/priv-app').mkdir(exist_ok=True)
    (destination/'system_ext/priv-app').mkdir(exist_ok=True)
    (destination.parent/(destination.name+'-fixture.json')).write_text(json.dumps({'source':str(source),'target':str(destination),'purpose':'selective carrier and metadata integration fixture','full_rom_snapshot':False,'copied':sorted(selected)},indent=2)+'\n')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--port',type=Path,required=True);p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();prepare(a.port,a.source,a.output)
