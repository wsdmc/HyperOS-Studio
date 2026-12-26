#!/usr/bin/env python3
"""Install current named keylayouts into temporary projects through shared tools."""
from pathlib import Path
import importlib.util
import json
import os
import subprocess
import tempfile

HERE=Path(__file__).resolve().parents[1]
PORT=HERE.parents[2]
spec=importlib.util.spec_from_file_location('wake_assets',HERE/'build.py')
wake=importlib.util.module_from_spec(spec)
spec.loader.exec_module(wake)
hardware=PORT/'devices/oneplus13/config/native_wake_sensors.json'
values=json.loads(hardware.read_text())

for profile in ('DNA_config','config'):
    with tempfile.TemporaryDirectory(prefix='tristate-keylayouts-') as tmp:
        root=Path(tmp);project=root/'project';assets=root/'assets'
        metadata=project/profile;metadata.mkdir(parents=True)
        odm=project/'odm';(odm/'etc/selinux').mkdir(parents=True)
        (project/'product/etc/device_features').mkdir(parents=True)
        (project/'product/etc/device_features/test_donor.xml').write_text('<features/>\n')
        (project/'product/etc/build.prop').write_text('ro.product.device=test_donor\n')
        (odm/'etc/build.prop').write_text('ro.product.device=test_base\n')
        context_name='odm_contexts.txt' if profile=='DNA_config' else 'odm_file_contexts'
        fs_name='odm_fsconfig.txt' if profile=='DNA_config' else 'odm_fs_config'
        contexts=metadata/context_name;fsconfig=metadata/fs_name
        contexts.write_text('# retain metadata comment\n/odm/etc u:object_r:vendor_configs_file:s0\n')
        fsconfig.write_text('odm/etc 0 0 0755\n')
        runtime=[odm/'etc/selinux/odm_file_contexts',odm/'etc/selinux/precompiled_file_contexts']
        for p in runtime:p.write_text('/odm/etc u:object_r:vendor_configs_file:s0\n')
        names=wake.build_assets(hardware,assets)
        alias='oplus_'+values['SLIDER_INPUT']+'.kl'
        assert alias in names
        # An abandoned file in an old record must not be copied by a glob.
        (assets/'assets/odm/usr/keylayout/unrelated_stale.kl').write_text('key 1 F12\n')
        # Refresh after an old record loses the new alias; Java is not rebuilt.
        (assets/'assets/odm/usr/keylayout'/alias).unlink()
        wake.build_assets(hardware,assets)
        command=['bash',str(HERE/'install_keylayouts.sh'),str(project),str(assets)]
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
        subprocess.run(command,check=True,env=env,stdout=subprocess.DEVNULL)
        expected=f"key {values['SLIDER_SCAN']} F3 WAKE"
        assert expected in (odm/'usr/keylayout'/alias).read_text()
        assert not (odm/'usr/keylayout/unrelated_stale.kl').exists()
        assert (odm/'usr/keylayout'/alias).stat().st_mode & 0o777 == 0o644
        assert f'odm/usr/keylayout/{alias} 0 0 0644' in fsconfig.read_text()
        for p in [contexts,*runtime]:
            matching=[line for line in p.read_text().splitlines()
                      if line.split() and line.split()[0].replace('\\','')=='/odm/usr/keylayout/'+alias]
            assert len(matching)==1 and matching[0].endswith('u:object_r:vendor_keylayout_file:s0')
        assert '# retain metadata comment' in contexts.read_text()
        before={p:p.read_bytes() for p in [contexts,fsconfig,*runtime]}
        subprocess.run(command,check=True,env=env,stdout=subprocess.DEVNULL)
        assert all(p.read_bytes()==data for p,data in before.items())
        print(profile+': alias installed; stale record refreshed; metadata and repeat install passed')
