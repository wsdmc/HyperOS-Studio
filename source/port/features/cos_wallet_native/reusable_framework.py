"""Install the user's unchanged LSP framework as an app-local classloader dependency."""
from pathlib import Path
import re
import subprocess
import sys
import zipfile
from support import resolve_aapt2, safe

TARGET='system/system/framework/cos-wallet/oplus-fwk.jar'


def framework_rows(port,here,config,wallet,record):
    spec=config['reusable_framework']
    if spec['loading']!='append_to_wallet_classloader' or spec['target']!=TARGET:
        raise ValueError('Unexpected wallet-only framework mapping')
    source=safe(here,spec['source'],True)
    if not source.is_file():raise ValueError('Missing prepared LSP framework JAR')
    with zipfile.ZipFile(source) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)) or 'classes.dex' not in names:
            raise ValueError('Invalid prepared LSP framework archive')
    sys.path.insert(0,str(Path(port)/'tools'))
    from native_smali import class_owners
    if 'Lcom/oplus/osense/task/BgRunningCallback;' not in class_owners(source):
        raise ValueError('Prepared LSP framework lacks expected OSense class')
    text=subprocess.run([str(resolve_aapt2(port,config)),'dump','xmltree',str(wallet),'--file','AndroidManifest.xml'],
                        check=True,capture_output=True,text=True,encoding='utf-8',errors='replace').stdout
    if not re.search(r':usesNonSdkApi\([^)]*\)=true\b',text):
        raise ValueError('Prepared FinShell lacks system-app hidden API opt-in for LSP loading')
    with zipfile.ZipFile(wallet) as archive:
        helper_owner=class_owners(wallet).get('Llocal/mio/walletnative/WalletCompat;')
        if not helper_owner:raise ValueError('Prepared FinShell lacks WalletCompat')
        dex=archive.read(helper_owner)
        if b'/system/framework/cos-wallet/oplus-fwk.jar' not in dex or b'addDexPath' not in dex:
            raise ValueError('Prepared FinShell lacks app-local LSP loader')
    def row(path,src,provenance):
        return {'path':path,'source':str(src),'directory':False,
                'contexts':'/'+re.escape(path)+' u:object_r:system_file:s0',
                'fsconfig':path+' 0 0 0644','provenance':provenance}
    return [row(TARGET,source,'user_approved_lsp_jar_unchanged')]
