#!/usr/bin/env python3
"""Run the real optional shell branches against temporary confirmed display assets."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE=Path(__file__).resolve().parents[1]
script=(HERE/'apply.sh').read_text()
block=script.split('# BEGIN OPTIONAL DISPLAY PAYLOADS',1)[1].split('# END OPTIONAL DISPLAY PAYLOADS',1)[0]
settings=script[script.index('fusion_mode='):script.index('if [[ ! "$target_display_id"')]
STUBS=r"""
set -euo pipefail
std_print(){ :; }
skip_print(){ :; }
err_print(){ printf '%s\n' "$*" >&2; }
validate_source_file_manifest(){ :; }
validate_translated_contexts(){ :; }
validate_translated_fsconfig(){ :; }
apply_source_file_manifest(){ printf 'apply:%s\n' "$2" >> "$calls"; }
merge_translated_contexts_prefix(){ printf 'contexts:%s\n' "$2" >> "$calls"; }
merge_translated_fsconfig_prefix(){ printf 'fsconfig:%s\n' "$2" >> "$calls"; }
merge_contexts_file(){ printf 'rrocontexts:%s\n' "$2" >> "$calls"; }
merge_translated_fsconfig(){ printf 'rrofsconfig:%s\n' "$2" >> "$calls"; }
"""
def main():
    results=[]
    with tempfile.TemporaryDirectory(prefix='coloros-preserve-') as temp:
        root=Path(temp)
        (root/'system_ext/etc/fusionlight_profile').mkdir(parents=True)
        (root/'product/overlay').mkdir(parents=True)
        confirmed=root/'product/overlay/DevicesOverlay.apk';confirmed.write_bytes(b'confirmed-overlay')
        profile=root/'system_ext/etc/fusionlight_profile/fusionlight_Main_1_3.json';profile.write_bytes(b'confirmed-profile')
        metadata=root/'metadata';metadata.write_bytes(b'confirmed-metadata')
        env=os.environ.copy();env.update(project_dir=str(root),my_product_dir=str(root/'missing-source'),calls=str(root/'calls'),fusion_manifest='missing-fusion',rro_manifest='missing-rro',my_product_contexts='source-contexts',my_product_fsconfig='source-fsconfig',system_ext_contexts=str(metadata),system_ext_fsconfig=str(metadata),product_contexts=str(metadata),product_fsconfig=str(metadata),rro_contexts_patch='missing-patch')
        for fusion,rro,expected in [('preserve','preserve',0),('source','preserve',3),('preserve','source',3),('source','source',6)]:
            (root/'calls').write_text('')
            env.update(fusion_mode=fusion,rro_mode=rro)
            done=subprocess.run(['bash','-c',STUBS+block],env=env,capture_output=True,text=True)
            if done.returncode:raise RuntimeError(done.stderr)
            calls=(root/'calls').read_text().splitlines()
            assert len(calls)==expected,(fusion,rro,calls)
            assert confirmed.read_bytes()==b'confirmed-overlay'
            assert profile.read_bytes()==b'confirmed-profile'
            assert metadata.read_bytes()==b'confirmed-metadata'
            results.append({'fusion':fusion,'rro':rro,'migration_calls':len(calls),'exit_code':0})
        env.pop('COLOROS_FUSIONLIGHT_MODE',None);env.pop('COLOROS_DISPLAY_RRO_MODE',None)
        done=subprocess.run(['bash','-c',STUBS+settings+'\nprintf "%s %s" "$fusion_mode" "$rro_mode"'],env=env,capture_output=True,text=True)
        assert done.returncode==0 and done.stdout=='preserve preserve',done
        env['COLOROS_DISPLAY_RRO_MODE']='unexpected'
        done=subprocess.run(['bash','-c',STUBS+settings],env=env,capture_output=True,text=True)
        assert done.returncode!=0,'invalid mode accepted'
        print(json.dumps({'branches':results,'defaults':'preserve preserve','invalid_mode_rejected':True,'scope':'actual shell branches with mocked shared migration functions'}))
if __name__=='__main__':main()
