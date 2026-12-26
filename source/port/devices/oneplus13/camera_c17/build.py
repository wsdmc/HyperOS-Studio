#!/usr/bin/env python3
"""Original v0.4.3 ROM material pipeline plus explicit C17 adapters, no test3 input."""
from __future__ import annotations
import argparse
import copy
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE/'engine'))
from core import Rom, Inputs, Base, plan, device_path
from native import Elf, Unsupported, branch, patch_yuv
from advanced import patch_server, patch_gbs, replace_dynamic_string
from bridge_guard import reusable_bridge
from configuration import patch_camera_config, hardware_info
from vendor_catalog import inspect_rom
from audit import elf_summary
ASSETS = HERE/'engine/assets'
PACKAGES = {'com.oplus.camera','com.oneplus.gallery','com.oplus.aiunit','com.coloros.video',
            'com.oplus.stdid','com.oplus.appplatform','local.mio.oplus.gallery.permissions'}


def codec_declarations(root, current, stock):
    """Read the current Include tree, retaining stock's optional missing files.

    Android's MediaCodecsXmlParser ignores NAME_NOT_FOUND from an Include in an
    otherwise valid document. Only a missing edge already present in this run's
    unmodified hardware source has that allowance here; missing generated files
    and files removed from the working tree still fail.
    """
    inherited_missing = {}

    def include_path(parent, href):
        if not re.fullmatch(r'media_codecs_[A-Za-z0-9_.]+\.xml', href):
            raise Unsupported('Unsafe codec Include: ' + href)
        return str(PurePosixPath(parent).parent / href)

    def collect(rel, stack=()):
        if rel in stack:
            raise Unsupported('Codec Include cycle: ' + rel)
        data = current(rel)
        if data is None:
            original_parent = stock.find(stack[-1]) if stack else None
            if original_parent is not None and stock.find(rel) is None:
                original = ET.fromstring(original_parent.read_bytes())
                if any(include_path(stack[-1], node.get('href', '')) == rel
                       for node in original.iter('Include')):
                    inherited_missing[(stack[-1], rel)] = {
                        'parent': stack[-1], 'include': rel,
                        'source': str(original_parent),
                        'reason': 'Unmodified stock also references this absent optional Include; preserve XML and Android NAME_NOT_FOUND handling',
                    }
                    return []
            raise Unsupported('Missing current codec Include: ' + rel)
        xml = ET.fromstring(data)
        rows = []
        for section in ('Decoders', 'Encoders'):
            rows += [(section, node.get('name'), node.get('type'))
                     for node in xml.findall(section + '/MediaCodec')
                     if node.get('update') != 'true']
        for node in xml.iter('Include'):
            rows += collect(include_path(rel, node.get('href', '')), stack + (rel,))
        return rows

    rows = collect(root)
    return rows, [inherited_missing[key] for key in sorted(inherited_missing)]


class Builder:
    def __init__(self, args):
        self.args = args
        self.target, self.stock = Rom(args.os4), Rom(args.donor)
        self.project = Rom(args.project)
        roots = [self.target.root.resolve(), self.stock.root.resolve(), self.project.root.resolve()]
        if any(a.is_relative_to(b) or b.is_relative_to(a) for i,a in enumerate(roots) for b in roots[i+1:]):
            raise ValueError('OS4, donor and project must be separate non-nested inputs')
        self.work = args.work.resolve()
        for source in [self.target.root,self.stock.root,self.project.root,HERE]:
            if self.work.is_relative_to(source):
                raise ValueError('Build work must be outside ROM/module inputs')
        self.work.mkdir(parents=True,exist_ok=True)
        self.out = self.work/'payload';self.out.mkdir()
        self.report = args.record.resolve();self.report.mkdir(parents=True,exist_ok=True)
        self.manifest,self.commands,self.omitted,self.audit = {},[],[],{}
        host_tag='windows-x86_64' if os.name=='nt' else 'linux-x86_64'
        ccroot=args.ndk/'toolchains/llvm/prebuilt'/host_tag/'bin'
        cands=([ccroot/'aarch64-linux-android33-clang.exe',ccroot/'aarch64-linux-android33-clang.cmd']
               if os.name=='nt' else [ccroot/'aarch64-linux-android33-clang'])
        self.cc=next((c for c in cands if c.is_file()),cands[0])
        if not self.cc.is_file():raise ValueError('Missing Android NDK clang: '+str(self.cc))
        if not shutil.which('patchelf'):raise ValueError('Missing patchelf')
        self.base=Base(str(HERE/'sources/compat-materials.zip'))

    def command(self, args):
        result=subprocess.run(list(map(str,args)),capture_output=True,text=True,encoding='utf-8',errors='replace')
        self.commands.append({'command':list(map(str,args)),'exit_code':result.returncode,'stdout':result.stdout,'stderr':result.stderr})
        (self.report/'build-commands.json').write_text(json.dumps(self.commands,indent=2)+'\n')
        if result.returncode:raise Unsupported('Command failed: '+str(args[0])+'\n'+result.stderr)
        return result.stdout

    def source(self, rom, rel):
        p=rom.find(rel)
        if not p:raise Unsupported('Missing current source: '+str(rom.root)+' / '+rel)
        return p

    def put(self, rel, data, source, reason, kind='generated'):
        from core import safe_rel
        rel=safe_rel(rel);p=self.out/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        self.manifest[rel]={'path':rel,'source':str(source),'kind':kind,'bytes':len(data),'reason':reason}
        return p

    def native(self):
        t=self.target
        catalog=inspect_rom(self.stock)
        package=catalog['package']
        if package['type']!=0 or package['count']!=128 or not 0<=package['index']<65536:
            raise Unsupported('Unsupported CHI packageName declaration: '+str(package))
        self.audit['c17_vendor_catalog']=catalog
        self.audit['stock_hardware']=hardware_info(self.stock)
        original=self.source(t,'system/bin/cameraserver').read_bytes()
        if 'libsatbridge.so' in Elf(original).needed:
            raise Unsupported('OS4 source cameraserver is already patched; supply current untouched ROM input')
        server,audit=patch_server(original,configure_injector=('libop13tag.so','op13_inject'))
        checked=Elf(server)
        for edge in audit['hook_edges']:
            at_va,to_va=int(edge['at'],16),int(edge['target'],16)
            if checked.read(at_va,4)!=branch(at_va,to_va):
                raise Unsupported('Final cameraserver hook verification failed: '+edge['at'])
        client=self.source(t,'system/lib64/libcamera_client.so').read_bytes()
        baseline_client=ASSETS/'baseline/libcamera_client.so'
        client_guard=reusable_bridge(client,baseline_client.read_bytes() if baseline_client.is_file() else None)
        private=replace_dynamic_string(client,'libcamera_client.so','libcamera_hyp.so','DT_SONAME')
        private_path=self.put('system/lib64/libcamera_hyp.so',private,self.source(t,'system/lib64/libcamera_client.so'),
                              'Rename current target SONAME; keep original target client code')
        link=self.work/'link';link.mkdir()
        shutil.copyfile(private_path,link/'libcamera_hyp.so')
        shutil.copyfile(self.source(t,'system/lib64/libcamera_metadata.so'),link/'libcamera_metadata.so')
        # Native bridge source comes from original tool family, linked to the newly produced client.
        bridge=self.work/'libsatbridge.so'
        self.command([self.cc,'-shared','-fPIC','-O2','-fvisibility=hidden','-fno-stack-protector',
                      '-mno-outline-atomics','-mbranch-protection=standard','-nostdlib',
                      '-Wl,-soname,libsatbridge.so','-Wl,--no-as-needed',
                      '-Wl,--allow-shlib-undefined','-Wl,-z,max-page-size=16384','-o',bridge,
                      HERE/'engine/sat_bridge.c',private_path])
        self.put('system/lib64/libsatbridge.so',bridge.read_bytes(),'engine/sat_bridge.c','Recompiled bridge against this run current private client')
        tag=self.work/'libop13tag.so'
        self.command([self.cc,'-shared','-fPIC','-O2','-fvisibility=hidden','-mbranch-protection=standard',
                      '-Wall','-Wextra','-Werror',
                      '-Wl,-z,defs','-Wl,-soname,libop13tag.so','-DOP13_PACKAGE_INDEX='+str(package['index']),
                      HERE/'engine/tag_resolver.c','-L'+str(link),'-lcamera_hyp','-lcamera_metadata','-llog','-ldl','-o',tag])
        self.put('system/lib64/libop13tag.so',tag.read_bytes(),'engine/tag_resolver.c','C17 runtime descriptor resolver, index from this donor CHI declaration')
        self.put('system/bin/cameraserver',server,self.source(t,'system/bin/cameraserver'),
                 'Dynamic symbol-scoped N001/N002/N003/N008 + C17 configure hook')
        cfg_va=audit['sat_offsets']['cfg']
        audit.update(dynamic_hook=cfg_va,package_index=package['index'],
                     package_tag_strategy='runtime per-provider descriptor; no fixed section base',
                     client_abi_guard=client_guard,
                     configure_relocation=[m for m in audit['mapping'] if 'configureStreamsLocked' in m['symbol']])
        self.audit['cameraserver']=audit
        for name in ['libandroid.so','libnativewindow.so']:
            path=self.source(t,'system/lib64/'+name)
            data,a=patch_yuv(path.read_bytes(),kind=name)
            self.put('system/lib64/'+name,data,path,'Dynamic symbol-scoped N004 patch_yuv on current file');self.audit[name]=a
        name='libstagefright_bufferqueue_helper.so';path=self.source(t,'system/lib64/'+name)
        data,a=patch_gbs(path.read_bytes(),gui=self.source(t,'system/lib64/libgui.so').read_bytes())
        self.put('system/lib64/'+name,data,path,'Dynamic symbol-scoped N006 patch_gbs with current libgui vtable verification');self.audit[name]=a

    def materials(self):
        inputs=Inputs(os4=str(self.target.root),donor=str(self.stock.root),base=str(self.base.path))
        upstream=plan(inputs)
        (self.report/'upstream-material-plan.json').write_text(json.dumps(upstream,indent=2,ensure_ascii=False)+'\n')
        for row in upstream['files']:
            rel=row['destination'];dev=device_path(rel)
            reason=None
            if rel in self.manifest:continue
            if not rel.startswith('system/'):reason='Native-ROM installer handles scripts, props and existing framework policy'
            elif rel.startswith(('system/vendor/','system/odm/')):reason='C17 hardware adapters source this donor explicitly'
            elif 'dolby_vision.cfg' in rel:reason='Dolby source profile and current codec include merger handle configuration'
            elif rel=='system/system_ext/lib64/liboplushwui_jni.so':reason='C17 UniRender ABI unavailable on target; no bundled consumer'
            elif rel=='system/lib64/libocg.so':reason='Retired by original tool'
            elif rel.startswith(('system/lib/','system/system_ext/lib/')):reason='ARM64-only camera payload'
            elif rel=='system/framework/oplus-fwk.jar':reason='Use independent system_ext JAR declaration'
            elif rel.endswith('.xml'):reason='Rebuild bounded permission/shared-library XML below'
            elif row['source_kind'] in ('donor','fallback') and self.target.find(dev):reason='Target supplies existing generic library; preserve current ABI'
            if reason:self.omitted.append({'path':rel,'reason':reason});continue
            kind=row['source_kind']
            if kind=='base':data=self.base.read(rel);source=str(self.base.path)+'!/'+rel
            elif kind in ('donor','fallback'):data=Path(row['source']).read_bytes();source=row['source']
            else:raise Unsupported('Original material plan unresolved: '+rel+' / '+kind)
            self.put(rel,data,source,row.get('purpose',row.get('policy_reason','')),kind='compat-material' if kind=='base' else 'stock-rom')
        # Keep the exact original generator's independent libraries and package scope.
        for rel in self.base.members:
            if not rel.endswith('.xml') or not any(x in rel for x in ['/permissions/','/default-permissions/','/sysconfig/']):continue
            tree=ET.fromstring(self.base.read(rel));kept=[]
            for child in tree:
                pkg=child.get('package') or child.get('name')
                if child.tag=='library' and child.get('name') in ['oplus-fwk','com.oplus.camera.unit.sdk','com.oplus.camera.unit.sdk.adapter']:kept.append(child)
                elif pkg in PACKAGES:kept.append(child)
            if kept:
                tree[:]=kept
                dest=rel if rel.startswith('system/system_ext/') else rel.replace('system/etc/','system/system_ext/etc/c17-legacy-',1)
                if '/etc/c17-legacy-' in dest:
                    dest=dest.replace('/etc/c17-legacy-','/etc/',1);dest=Path(dest).with_name('c17-'+Path(dest).name).as_posix()
                self.put(dest,ET.tostring(tree,encoding='utf-8',xml_declaration=True),str(self.base.path)+'!/'+rel,
                         'Original generator bounded XML, later consolidated into native permission grants')
        app='system/system_ext/priv-app/OplusAppPlatform/OplusAppPlatform.apk'
        self.put(app,self.base.read(app),str(self.base.path)+'!/'+app,'User-requested original AppPlatform; no resigning',kind='compat-material')
        lib=self.out/'system/lib64/libcameraservice.so'
        if 'libbase_camera.so' not in Elf(lib.read_bytes()).needed:self.command(['patchelf','--add-needed','libbase_camera.so',lib])
        self.manifest['system/lib64/libcameraservice.so'].update(bytes=lib.stat().st_size,
            reason='Original tool crDroid private extension provider, not OS4 cameraserver; add explicit fmt/libbase provider')

    def stock_patch(self,rel,replacements=(),soname=None,dest=None):
        source=self.source(self.stock,rel);target=self.put(dest or 'system/'+rel,source.read_bytes(),source,'Recreate C17 private dependency patch from selected donor')
        for old,new in replacements:
            needs=Elf(target.read_bytes()).needed
            if old in needs:self.command(['patchelf','--replace-needed',old,new,target])
            elif new not in needs:raise Unsupported('C17 dependency changed: '+rel+' expects '+old)
        if soname:self.command(['patchelf','--set-soname',soname,target])
        self.manifest[target.relative_to(self.out).as_posix()]['bytes']=target.stat().st_size

    def hardware(self):
        self.stock_patch('odm/lib64/libAlgoInterface.so')
        self.stock_patch('odm/lib64/libAlgoProcess.so',[('android.hardware.graphics.common-V5-ndk.so','android.hardware.graphics.common-V7-ndk.so')])
        self.stock_patch('odm/lib64/libsharebuffer_impl.so',[('libui.so','libui-c17.so'),('libutils.so','libutils-c17.so')])
        self.stock_patch('vendor/lib64/libui.so',[('android.hardware.graphics.common-V5-ndk.so','android.hardware.graphics.common-V7-ndk.so'),('libutils.so','libutils-c17.so')],
                         'libui-c17.so','system/vendor/lib64/libui-c17.so')
        self.stock_patch('vendor/lib64/libutils.so',soname='libutils-c17.so',dest='system/vendor/lib64/libutils-c17.so')
        for part in ['vendor','odm']:
            source=self.source(self.target,'system/lib64/android.hardware.graphics.common-V7-ndk.so')
            self.put('system/'+part+'/lib64/'+source.name,source.read_bytes(),source,'Current target graphics common V7 provider')
        rel='system/odm/lib64/libmsnativefilter.so'
        self.put(rel,self.base.read(rel),str(self.base.path)+'!/'+rel,'Original tool N007 named compatibility material; not falsely presented as a newly patched C17 filter',kind='compat-material')
        source=self.source(self.stock,'odm/etc/camera/config/oplus_camera_config')
        data,audit=patch_camera_config(source.read_bytes(),False)
        self.put('system/odm/etc/camera/config/oplus_camera_config',data,source,'Original config parser; preserve donor records and add supported super-text entry only')
        self.audit['camera_config']=audit

    def dolby(self):
        source=self.source(self.stock,'odm/etc/media_codecs_dolby_vision.xml')
        tree=ET.fromstring(source.read_bytes());pool={}
        for section in ['Decoders','Encoders']:
            for node in tree.findall(section+'/MediaCodec'):
                if node.get('type')=='video/dolby-vision':pool[node.get('name')]=(section,node)
        required={'c2.qti.dv.decoder','c2.qti.dv.decoder.secure','c2.qti.dv.encoder'}
        if not required<=set(pool):raise Unsupported('Donor Dolby codec definitions incomplete')
        def read(rel):
            candidate=self.out/('system/'+rel)
            if candidate.is_file():return candidate.read_bytes()
            project_source=self.project.find(rel)
            return project_source.read_bytes() if project_source else None
        reports=[]
        for rel in ['vendor/etc/media_codecs.xml','vendor/etc/media_codecs_sun.xml','vendor/etc/media_codecs_sun_vendor.xml']:
            before,inherited=codec_declarations(rel,read,self.stock)
            present={n for _,n,_ in before};missing=required-present
            for name in required&present:
                matches=[r for r in before if r[1]==name]
                if matches!=[(pool[name][0],name,'video/dolby-vision')]:raise Unsupported('Duplicate or incompatible existing codec: '+name)
            if missing:
                inc=ET.Element('Included')
                for sec in ['Decoders','Encoders']:
                    nodes=[copy.deepcopy(pool[name][1]) for name in sorted(missing) if pool[name][0]==sec]
                    if nodes:ET.SubElement(inc,sec).extend(nodes)
                ET.indent(inc,space='    ');href='media_codecs_mio_dolby_'+Path(rel).name
                self.put('system/vendor/etc/'+href,ET.tostring(inc,encoding='utf-8',xml_declaration=True)+b'\n',source,'Missing donor Dolby declarations only')
                original=read(rel)
                if original.count(b'</MediaCodecs>')!=1:raise Unsupported('Unexpected codec root: '+rel)
                patched=original.replace(b'</MediaCodecs>',('    <Include href="'+href+'" />\n</MediaCodecs>').encode())
                self.put('system/'+rel,patched,self.source(self.project,rel),'Merge current root; preserve other codecs and comments')
            else:
                self.put('system/'+rel,read(rel),self.source(self.project,rel),'Already contains required Dolby codecs; preserve current root')
                href='media_codecs_mio_dolby_'+Path(rel).name
                local=str(PurePosixPath(rel).parent/href)
                if any(i.get('href')==href for i in ET.fromstring(read(rel)).iter('Include')):
                    self.put('system/'+local,read(local),self.source(self.project,local),'Existing generated Dolby include; preserve on repeated run')
            after,after_inherited=codec_declarations(rel,read,self.stock)
            if any(after.count((pool[name][0],name,'video/dolby-vision'))!=1 for name in required):raise Unsupported('Dolby include validation failed')
            if inherited!=after_inherited:raise Unsupported('Inherited codec Include status changed: '+rel)
            for item in inherited:
                print('! WARN: 原厂可选 codec Include 缺失，保留原引用：'+item['include'],flush=True)
            reports.append({'root':rel,'added':sorted(missing),'declarations_verified':sorted(required),
                            'inherited_missing_includes':inherited})
        profile=self.source(self.stock,'my_product/etc/dolby_vision.cfg')
        # Explicit OnePlus13 profile alias is hardware configuration, not displayed system identity.
        for rel in ['system/etc/dolby_vision.cfg','system/odm/etc/dolby/display/PJZ110/dolby_vision.cfg',
                    'system/odm/etc/dolby/display/dolby_vision.cfg','system/odm/etc/dolby/dolby_vision.cfg',
                    'system/odm/etc/dolby_vision.cfg','system/odm/etc/surfaceflinger/dolby_vision.cfg',
                    'system/product/etc/dolby_vision.cfg','system/vendor/etc/dolby_vision.cfg','system/vendor/persist/display/dolby_vision.cfg']:
            self.put(rel,profile.read_bytes(),profile,'Selected donor display calibration')
        self.audit['dolby']=reports

    def finish(self):
        for name in ['cameraserver','libandroid.so','libnativewindow.so','libstagefright_bufferqueue_helper.so']:
            rel='system/bin/'+name if name=='cameraserver' else 'system/lib64/'+name
            working=self.source(self.project,rel).read_bytes()
            original=self.source(self.target,rel).read_bytes();patched=(self.out/rel).read_bytes()
            if working not in (original,patched):raise Unsupported('Worktree has conflicting changes: '+rel+'; refusing to overwrite')
        required={'system/bin/cameraserver','system/lib64/libcamera_hyp.so','system/lib64/libsatbridge.so','system/lib64/libop13tag.so',
                  'system/lib64/libandroid.so','system/lib64/libnativewindow.so','system/lib64/libstagefright_bufferqueue_helper.so'}
        if any(self.manifest[n]['kind']!='generated' for n in required):raise Unsupported('Core output was not regenerated')
        report={'status':'generated_from_current_sources','os4':str(self.target.root),'donor':str(self.stock.root),
                'project':str(self.project.root),'payload_dir':str(self.out),'old_module_used':False,'upstream':'Maga-King/oplus-camera-ota-helper v0.4.3',
                'files':list(self.manifest.values()),'omitted':self.omitted,'audit':self.audit,'runtime_verified':False}
        (self.report/'generation.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
        zip_path=self.args.output
        skip_full_zip=(bool(getattr(self.args,'no_zip',False)) or zip_path.is_dir()
                       or os.environ.get('OP13_CAMERA_SKIP_ZIP')=='1'
                       or (zip_path.resolve().parent==self.work.parent and os.environ.get('OP13_CAMERA_WRITE_ZIP')!='1'))
        if skip_full_zip:
            if not zip_path.is_dir():
                with zipfile.ZipFile(zip_path,'w',compression=zipfile.ZIP_STORED) as z:
                    z.writestr('.op13-payload-dir',str(self.out).encode('utf-8'))
            print('Generated',len(self.manifest),'files from selected ROMs and original tool materials:',self.out,flush=True)
            return
        with zipfile.ZipFile(zip_path,'w',compression=zipfile.ZIP_STORED) as z:
            for rel in sorted(self.manifest):
                info=zipfile.ZipInfo(rel);info.create_system=3;info.external_attr=(0o100755 if rel=='system/bin/cameraserver' else 0o100644)<<16
                z.writestr(info,(self.out/rel).read_bytes())
        print('Generated',len(self.manifest),'files from selected ROMs and original tool materials:',zip_path,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ['os4','donor','project','ndk','work','record','output']:p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--no-zip',action='store_true',help='Leave staged payload directory in place and emit a lightweight pointer archive')
    args=p.parse_args();builder=Builder(args)
    try:
        builder.native();builder.materials();builder.hardware();builder.dolby();builder.finish()
    finally:builder.base.close()

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,Unsupported,ET.ParseError,zipfile.BadZipFile) as e:
        print('! Camera auto-patch stopped: '+str(e),file=sys.stderr);raise SystemExit(1)
