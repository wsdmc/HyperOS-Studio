"""Replay the session's runtime repairs through the upstream tools; no backups/ADB."""
from pathlib import Path
import argparse
import concurrent.futures
import difflib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
import xml.etree.ElementTree as ET

HERE=Path(__file__).resolve().parent
PORT=HERE.parents[2]
DEVICE=HERE.parent
SECTIONS=('identity','density','fingerprint','brightness','light','fstab','kernel','jar','battery','padding')
ARCHIVE_SECTIONS={'jar','battery','padding'}


def _merge_prop_text(target_text, updates):
    if not updates:
        raise RuntimeError('Empty property override set')
    clean = {}
    for k, v in updates.items():
        k = k.strip()
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', k):
            raise RuntimeError('Invalid property key: ' + k)
        clean[k] = v.strip()
    written = set()
    out = []
    for raw_line in target_text.splitlines():
        cand = raw_line.lstrip()
        if cand.startswith('#'):
            cand = cand[1:].lstrip()
        eq = cand.find('=')
        key = cand[:eq].strip() if eq >= 0 else ''
        if key in clean:
            if key not in written:
                out.append(key + '=' + clean[key])
                written.add(key)
            continue
        out.append(raw_line)
    for k, v in clean.items():
        if k not in written:
            out.append(k + '=' + v)
    return '\n'.join(out) + ('\n' if out else '')

class Repairs:
    def __init__(self,args):
        self.args=args;self.project=args.project.resolve(strict=True)
        self.record=args.record;self.record.mkdir(parents=True,exist_ok=True)
        self.source=DEVICE/'sources';self.temp=None;self.changed=[];self.steps=[];self.patch=[]
        self._lock=threading.Lock();self._pm=None
    def _get_lock(self):
        lock=getattr(self,'_lock',None)
        if lock is None:
            lock=threading.Lock();self._lock=lock
        return lock
    def _partition_metadata(self):
        pm=getattr(self,'_pm',None)
        if pm is None:
            spec=importlib.util.spec_from_file_location('runtime_partition_metadata',PORT/'tools/partition_metadata.py')
            pm=importlib.util.module_from_spec(spec);sys.modules['runtime_partition_metadata']=pm;spec.loader.exec_module(pm)
            self._pm=pm
        return pm
    def _metadata_paths(self,part):
        for profile,c_tmpl,f_tmpl in (('DNA_config','{part}_contexts.txt','{part}_fsconfig.txt'),
                                      ('config','{part}_file_contexts','{part}_fs_config')):
            cfg=self.project/profile
            if cfg.is_dir():
                return self.target(profile+'/'+c_tmpl.format(part=part)),self.target(profile+'/'+f_tmpl.format(part=part))
        raise RuntimeError('Missing metadata profile directory (DNA_config or config) in '+str(self.project))
    def target(self,rel):
        p=self.project/rel
        if not p.resolve().is_relative_to(self.project):raise RuntimeError('Project path escapes: '+rel)
        if p.is_symlink():raise RuntimeError('Target is a symlink: '+rel)
        return p
    def run(self,label,argv):
        log=self.record/(label+'.log')
        cmd=[(a.as_posix() if isinstance(a,Path) else str(a)) for a in argv] if argv and argv[0]=='bash' else list(map(str,argv))
        with log.open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))
        if r.returncode:raise RuntimeError(label+' failed ('+str(r.returncode)+'): '+log.read_text(errors='replace')[-1800:])
        return r
    def helper(self,label,code,*args):
        return self.run(label,['bash','-c','set -euo pipefail\nsource "$1/tools/tools.sh"\ninit_port_env "$2"\n'+code,'op13',PORT,self.project,*args])
    def write(self,rel,data,uid=None,gid=None,mode=None):
        p=self.target(rel);before=p.read_bytes() if p.is_file() else None
        if before==data:return
        p.parent.mkdir(parents=True,exist_ok=True)
        info=p.stat() if p.exists() else None
        fd,name=tempfile.mkstemp(prefix='.op13-',dir=p.parent)
        try:
            with os.fdopen(fd,'wb') as f:f.write(data)
            if hasattr(os,'chown'):
                os.chown(name,uid if uid is not None else info.st_uid if info else 0,gid if gid is not None else info.st_gid if info else 0)
            os.chmod(name,mode if mode is not None else stat.S_IMODE(info.st_mode) if info else 0o644)
            os.replace(name,p)
        finally:
            Path(name).unlink(missing_ok=True)
        with self._get_lock():
            self.changed.append(rel)
            if b'\0' not in (before or b'')+data:
                try:self.patch.extend(difflib.unified_diff((before or b'').decode().splitlines(True),data.decode().splitlines(True),fromfile='a/'+rel,tofile='b/'+rel))
                except UnicodeDecodeError:pass
    def props(self,rel,updates):
        p=self.target(rel)
        if not p.is_file():
            with self._get_lock():self.steps.append({'warning':'missing property target','path':rel})
            return
        text=p.read_text(encoding='utf-8');existing={}
        for line in text.splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k,v=line.split('=',1);existing.setdefault(k.strip(),[]).append(v.strip())
        if all(existing.get(k)==[v] for k,v in updates.items()):return
        merged=_merge_prop_text(text,updates)
        if merged==text:return
        info=p.stat()
        fd,name=tempfile.mkstemp(prefix='.op13-prop-',dir=p.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8',newline='\n') as f:f.write(merged)
            if hasattr(os,'chown'):os.chown(name,info.st_uid,info.st_gid)
            os.chmod(name,stat.S_IMODE(info.st_mode))
            os.replace(name,p)
        finally:
            Path(name).unlink(missing_ok=True)
        with self._get_lock():
            self.changed.append(rel)
            self.patch.extend(difflib.unified_diff(text.splitlines(True),merged.splitlines(True),fromfile='a/'+rel,tofile='b/'+rel))
    def metadata(self,part,context,fsconfig,runtime=False):
        pm=self._partition_metadata()
        c_path,f_path=self._metadata_paths(part)
        pm.write_lines(c_path,pm.merge_metadata([context],pm.read_lines(c_path),'contexts'),'contexts',preserve_from=c_path)
        pm.write_lines(f_path,pm.merge_metadata([fsconfig],pm.read_lines(f_path),'fsconfig'),'fsconfig',preserve_from=f_path)
        if runtime:
            rt_path=self.target(f'{part}/etc/selinux/{part}_file_contexts')
            pm.write_lines(rt_path,pm.merge_metadata([context],pm.read_lines(rt_path),'contexts'),'contexts',preserve_from=rt_path)
    def _remove_stale(self,part,items):
        present=[]
        for item in items:
            target=self.target(item)
            if target.is_file():
                target.unlink()
                present.append(item)
        if not present:return
        pm=self._partition_metadata()
        c_path,f_path=self._metadata_paths(part)
        c_lines=pm.read_lines(c_path);f_lines=pm.read_lines(f_path)
        for item in present:
            rel_in_part=item.removeprefix(part+'/')
            c_prefix='/'+part+'/'+rel_in_part;f_prefix=part+'/'+rel_in_part
            pm.validate_prefix('contexts',c_prefix);pm.validate_prefix('fsconfig',f_prefix)
            c_lines=pm.remove_prefix(c_lines,'contexts',c_prefix)
            f_lines=pm.remove_prefix(f_lines,'fsconfig',f_prefix)
        pm.write_lines(c_path,c_lines,'contexts',preserve_from=c_path)
        pm.write_lines(f_path,f_lines,'fsconfig',preserve_from=f_path)
        with self._get_lock():self.changed.extend(present)
    def identity(self):
        paths={'system':'system/system/build.prop','system_ext':'system_ext/etc/build.prop','product':'product/etc/build.prop','vendor':'vendor/build.prop','odm':'odm/etc/build.prop'}
        # Snapshot current assembled Xiaomi sources before writing any target.
        inputs=dict(paths,vendor='mi_vendor/build.prop',odm='mi_odm/etc/build.prop',
                    odm_dlkm='mi_vendor/odm_dlkm/etc/build.prop')
        sources={}
        for part,rel in inputs.items():
            path=self.target(rel)
            if not path.is_file():
                self.steps.append({'warning':'missing current identity source','path':rel})
                continue
            values={}
            for line in path.read_text().splitlines():
                line=line.strip()
                if not line or line.startswith('#') or '=' not in line:continue
                key,value=(x.strip() for x in line.split('=',1))
                if key in values and values[key]!=value:
                    raise RuntimeError('Conflicting current identity property: '+rel+': '+key)
                values[key]=value
            sources[part]=values
        if not {'odm','product'}<=sources.keys():
            self.steps.append({'warning':'identity skipped: current Xiaomi mi_odm/product sources required'})
            return
        (self.record/'identity-inputs.json').write_text(json.dumps({
            'mode':'current_assembled_inputs','inputs':inputs,
            'release':sources['product'].get('ro.build.version.incremental'),
            'archived_identity_used':False},indent=2))
        odm=sources['odm'];product=sources['product']
        keys=('brand','manufacturer','device','model','name','marketname','cert')
        ident={k:odm['ro.product.odm.'+k] for k in keys}
        fp=f"{ident['brand']}/{ident['name']}/{ident['device']}:{product['ro.build.version.release']}/{product['ro.build.id']}/{product['ro.build.version.incremental']}:{product['ro.build.type']}/{product['ro.build.tags']}"
        glob={'ro.product.'+k:v for k,v in ident.items()}
        glob.update({k:v for k,v in odm.items() if k.endswith('_for_attestation')})
        glob.update({'ro.build.product':ident['device'],'ro.build.fingerprint':fp,'ro.build.display.id':product['ro.build.display.id'],'ro.build.display.full_id':product['ro.build.version.incremental'],'ro.build.version.incremental':product['ro.build.version.incremental'],'ro.build.description':product['ro.build.description'],'ro.product.property_source_order':odm['ro.product.property_source_order']})
        for part,rel in paths.items():
            if part not in sources:continue
            src=sources[part];vals=dict(glob)
            vals.update({'ro.product.'+part+'.'+k:v for k,v in ident.items()})
            for k in ('ro.'+part+'.build.fingerprint','ro.'+part+'.build.version.incremental'):vals[k]=src[k]
            if part=='odm':vals['ro.vendor.build.fingerprint']=odm['ro.vendor.build.fingerprint']
            self.props(rel,vals)
            text=self.target(rel).read_text();text=re.sub(r'(?m)^(import .*?(?:\$\{ro.boot\.|/mnt/vendor/my_).*)$',r'# Identity isolation: \1',text);self.write(rel,text.encode())
        vals=dict(glob);vals.update({'ro.product.odm.'+k:v for k,v in ident.items()});vals.update({'ro.vendor.product.oem':ident['model'],'ro.vendor.product.device.oem':ident['device'],'ro.vendor.oplus.market.name':ident['marketname'],'ro.odm.build.fingerprint':odm['ro.odm.build.fingerprint'],'ro.odm.build.version.incremental':odm['ro.odm.build.version.incremental']})
        self.props('odm/build.prop',vals)
        rel='vendor/odm_dlkm/etc/build.prop'
        if self.target(rel).is_file():
            src=sources.get('odm_dlkm')
            if src:
                vals={'ro.product.odm_dlkm.'+k:v for k,v in ident.items()};vals.update({k:src[k] for k in ('ro.odm_dlkm.build.fingerprint','ro.odm_dlkm.build.version.incremental')});self.props(rel,vals)
        rel='odm/etc/fingerprint.json'
        if self.target(rel).is_file():
            data=json.loads(self.target(rel).read_text())
            for row in data:
                for k,v in ident.items():
                    if k in ('device','model','manufacturer','brand'):row[k]=v
                row['product']=ident['name']
                for key in ('base_oses','emer_base_oses'):
                    for entry in row.get(key,[]):
                        for k in entry:entry[k]=fp
            self.write(rel,(json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode())
        for rel in ('odm/etc/dolby/display/dolby_vision.cfg','odm/etc/surfaceflinger/dolby_vision.cfg'):
            if self.target(rel).is_file():self.write(rel,re.sub(r'(?m)^# Brand Model Number: OnePlus PJZ110$', '# Brand Model Number: '+ident['brand']+' '+ident['model'],self.target(rel).read_text()).encode())
        rel='odm/etc/precache/com.oplus.camera/rt/com.android.skia.shaders_cache_predata_info'
        if self.target(rel).is_file():self.write(rel,re.sub(r'(?m)^OTA Version:PJZ110[^\r\n]*$', 'OTA Version:'+product['ro.build.version.incremental'],self.target(rel).read_text()).encode())
    def density(self):
        h=self.source/'hardware';os3=dict(line.split('=',1) for line in (h/'os3-odm.prop').read_text().splitlines() if '=' in line and not line.lstrip().startswith('#'))
        dpi=os3['ro.sf.lcd_density'];lower=os3['persist.sys.miui_resolution'].split(',')[-1]
        for rel in ('system/system/build.prop','product/etc/build.prop','odm/etc/build.prop'):self.props(rel,{'ro.sf.lcd_density':dpi})
        self.props('odm/etc/build.prop',{'persist.sys.miui_resolution':'1440,3168,'+dpi,'persist.sys.miui_default_resolution':'1440x3168','ro.vendor.fps.switch.default':'true'})
        self.props('product/etc/build.prop',{'persist.miui.density_v2':'600'})
        rel='vendor/bin/init.qcom.early_boot.sh';p=self.target(rel)
        if p.is_file():
            pattern=r'(elif \[ \$fb_width -ge 1440 \]; then\n[ \t]*setprop vendor\.display\.lcd_density )\d+(\n[ \t]*elif \[ \$fb_width -ge 1080 \]; then\n[ \t]*setprop vendor\.display\.lcd_density )\d+'
            ref=re.search(pattern,(h/'os3-early_boot.sh').read_text());match=re.search(pattern,p.read_text())
            if not ref or not match:raise RuntimeError('Framebuffer density branches changed; adapt this named function.')
            donor_values=re.findall(r'setprop vendor\.display\.lcd_density (\d+)',ref[0])
            text=re.sub(pattern,lambda m:m[1]+donor_values[0]+m[2]+lower,p.read_text(),count=1);self.write(rel,text.encode());self.run('density-shell',['bash','-n',p])
    def fingerprint(self):
        rel='vendor/etc/permissions/android.hardware.fingerprint.xml';source=self.source/'hardware/android.hardware.fingerprint.xml'
        node=ET.fromstring(source.read_bytes())
        if not any(n.get('name')=='android.hardware.fingerprint' for n in node):raise RuntimeError('Fingerprint feature source changed')
        self.write(rel,source.read_bytes(),0,0,0o644)
        self.metadata('vendor',r'/vendor/etc/permissions/android\.hardware\.fingerprint\.xml u:object_r:vendor_configs_file:s0',rel+' 0 0 0644',True)
        self.props('odm/build.prop',{'ro.hardware.fp.fod':'true','ro.hardware.fp.fod.c':'true','persist.vendor.sys.fp.vendor':'oplus','persist.vendor.sys.fp.fod.location.X_Y':'610,2243','persist.vendor.sys.fp.fod.size.width_height':'221,221'})
        self.props('odm/etc/build.prop',{'persist.sys.miui_default_resolution':'1440x3168'})
    def brightness(self):
        a='4630946756802996883';b='4630946983774026899'
        for part in ('product','vendor'):
            src=self.target(part+'/etc/displayconfig/display_id_'+a+'.xml')
            if not src.is_file():self.steps.append({'warning':'display curve not generated','partition':part});continue
            if ET.fromstring(src.read_bytes()).tag!='displayConfiguration':raise RuntimeError('Display curve root changed')
            rel=part+'/etc/displayconfig/display_id_'+b+'.xml';self.write(rel,src.read_bytes(),0,0,0o644)
            self.metadata(part,'/'+rel.replace('.','\\.')+' u:object_r:'+('vendor_configs_file' if part=='vendor' else 'system_file')+':s0',rel+' 0 0 0644')
    def light(self):
        rel='vendor/etc/sensors/hals.conf';p=self.target(rel)
        lines=p.read_text().splitlines(keepends=True);active=[x.strip() for x in lines if x.strip() and not x.lstrip().startswith('#')]
        if sum(active.count(x) for x in ('sensors.qsh.so','sensors.qsh_wrapper.so'))!=1:raise RuntimeError('QSH HAL registration changed')
        source=self.source/'hardware/sensors.qsh_wrapper.so'
        self.write('vendor/lib64/sensors.qsh_wrapper.so',source.read_bytes(),0,0,0o644)
        self.write(rel,''.join(x.replace('sensors.qsh.so','sensors.qsh_wrapper.so') if x.strip()=='sensors.qsh.so' else x for x in lines).encode())
        self.metadata('vendor',r'/vendor/lib64/sensors\.qsh_wrapper\.so u:object_r:vendor_file:s0','vendor/lib64/sensors.qsh_wrapper.so 0 0 0644',True)
    def fstab(self):
        result=subprocess.run(['rg','--files','-g','*fstab*',str(self.project/'vendor')],capture_output=True,text=True,encoding='utf-8',errors='replace')
        if result.returncode not in (0,1):raise RuntimeError(result.stderr)
        removed=[]
        for name in result.stdout.splitlines():
            p=Path(name);rel=p.relative_to(self.project).as_posix();lines=p.read_text().splitlines(keepends=True);keep=[]
            for line in lines:
                fields=line.split('#',1)[0].split()
                if not fields:keep.append(line);continue
                if len(fields)!=5:raise RuntimeError('Unsupported fstab row: '+rel)
                src,mount,kind,options,flags=fields
                drop=Path(src).name.startswith('my_') or mount.startswith('/my_') or kind=='overlay' and re.search(r'(?:^|[=:,])/my_[A-Za-z0-9_]+(?:/|[,:]|$)',options)
                if drop:removed.append({'path':rel,'row':line.rstrip()})
                else:keep.append(line)
            self.write(rel,''.join(keep).encode())
        (self.record/'my-mounts-removed.json').write_text(json.dumps(removed,ensure_ascii=False,indent=2))
    def kernel(self):
        for rel,service,prop in (('system_ext/etc/init/init.launch_boost.rc','iorapd','sys.op13.iorap.ready'),('system_ext/etc/init/init.milletmonitor.rc','millet_monitor','sys.millet.bridge.ready')):
            p=self.target(rel)
            if not p.is_file():self.steps.append({'warning':'optional RC missing','path':rel});continue
            text=p.read_text();pat=r'(?m)^service '+service+r'[^\n]*\n(?:[ \t]+[^\n]*\n)*';match=re.search(pat,text)
            if not match:raise RuntimeError('Optional service definition changed: '+service)
            block=match[0]
            for flag in ('disabled','oneshot'):
                if not re.search(r'(?m)^\s+'+flag+r'\s*$',block):block=block.split('\n',1)[0]+'\n    '+flag+'\n'+block.split('\n',1)[1]
            text=text[:match.start()]+block+text[match.end():]
            trigger='on property:persist.sys.stability.PrereadEnable=true' if service=='iorapd' else 'on property:sys.millet.monitor=1'
            if trigger in text and prop not in text:text=text.replace(trigger,trigger+' && property:'+prop+'=1',1)
            self.write(rel,text.encode())
        fragment=(HERE/'assets/kernel-ready-property.cil').read_text()+'\n'+(HERE/'assets/qguard-runtime-linker.cil').read_text()+'\n(typepermissive qsguard)\n'
        (self.record/'runtime-policy.cil').write_text(fragment)
        shutil.copyfile(HERE/'assets/kernel-ready-property-contexts.txt',self.record/'runtime-property-contexts.txt')
    def jar(self):
        rel='system_ext/framework/miui-services.jar';p=self.target(rel)
        driver=HERE/'patch_runtime_jar.sh'
        self.run('runtime-jar',['bash',driver,PORT,p,self.temp/'jar',self.record,HERE])
        result=json.loads((self.record/'runtime-jar.json').read_text())
        if not result['changed_dex']:
            with self._get_lock():self.steps.append({'jar':'complete runtime repairs semantically validated; no build'})
            return
        with self._get_lock():self.changed.append(rel)
        stale=[rel+'.fsv_meta',rel+'.prof',rel+'.bprof']
        for arch in ('arm64','arm'):
            for suffix in ('.odex','.vdex','.art'):
                stale.append('system_ext/framework/oat/'+arch+'/miui-services'+suffix)
        self._remove_stale('system_ext',stale)
    def battery(self):
        rel='system/system/framework/framework-res.apk';p=self.target(rel);compiled=Path(os.environ['OP13_POWER_PROFILE_AXML']) if os.environ.get('OP13_POWER_PROFILE_AXML') else self.source/'hardware/power_profile.axml'
        with zipfile.ZipFile(p) as z:already=z.read('res/xml/power_profile.xml')==compiled.read_bytes()
        if not already:
            self.run('battery-resource',['bash',HERE/'patch_power_profile.sh',PORT,p,compiled,self.temp/'battery'])
            with self._get_lock():self.changed.append(rel)
        side=rel+'.fsv_meta'
        if self.target(side).exists():
            self._remove_stale('system',[side])
    def padding(self):
        rel='product/overlay/DevicesOverlay.apk'
        self.run('statusbar-padding',['bash',HERE/'patch_statusbar_padding.sh',PORT,self.target(rel),self.source/'hardware/DevicesOverlay-os3.apk',self.temp/'padding',self.record])
        padding_changed=json.loads((self.record/'padding.json').read_text())['changed']
        paths_changed=json.loads((self.record/'padding-resource-paths.json').read_text())['changed_paths']
        if padding_changed or paths_changed:
            with self._get_lock():self.changed.append(rel)
    def apply(self):
        with tempfile.TemporaryDirectory(prefix='op13-runtime-') as tmp:
            self.temp=Path(tmp)
            selected=list(self.args.section or SECTIONS)
            idx=0
            while idx<len(selected):
                if selected[idx] in ARCHIVE_SECTIONS:
                    batch=[]
                    while idx<len(selected) and selected[idx] in ARCHIVE_SECTIONS and selected[idx] not in batch:
                        batch.append(selected[idx]);idx+=1
                    if len(batch)>1:
                        print('OP13 runtime (parallel): '+', '.join(batch),flush=True)
                        with concurrent.futures.ThreadPoolExecutor(max_workers=len(batch)) as pool:
                            futs={sec:pool.submit(getattr(self,sec)) for sec in batch}
                            for sec in batch:
                                futs[sec].result()
                                self.steps.append({'section':sec,'status':'completed'})
                    else:
                        sec=batch[0]
                        print('OP13 runtime: '+sec,flush=True);getattr(self,sec)();self.steps.append({'section':sec,'status':'completed'})
                else:
                    sec=selected[idx];idx+=1
                    print('OP13 runtime: '+sec,flush=True);getattr(self,sec)();self.steps.append({'section':sec,'status':'completed'})
        state={'status':'runtime_repairs_applied','project':str(self.project),'changed_files':sorted(set(self.changed)),'steps':self.steps,'automatic_backups_created':False,'image_built':False,'device_modified':False,'compiled':False,'policy_source':str(self.record/'runtime-policy.cil'),'at':time.strftime('%Y-%m-%dT%H:%M:%S%z')}
        (self.record/'runtime.patch').write_text(''.join(self.patch))
        (self.record/'installed.json').write_text(json.dumps(state,ensure_ascii=False,indent=2))
        print('Runtime repairs complete; '+str(len(state['changed_files']))+' changed paths. Policy handled by the ordered merge stage.')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',type=Path,required=True);p.add_argument('--record',type=Path,required=True);p.add_argument('--section',choices=SECTIONS,action='append');args=p.parse_args()
    Repairs(args).apply()
if __name__=='__main__':main()
