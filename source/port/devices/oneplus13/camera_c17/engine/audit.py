"""Offline audits only. Presence is not proof of Android linker accessibility."""
from __future__ import annotations
import io
import re
import zipfile
from pathlib import Path
from elftools.elf.elffile import ELFFile
from core import Base, Rom, device_path


def elf_summary(data):
    e=ELFFile(io.BytesIO(data))
    dynamic=e.get_section_by_name('.dynamic')
    needed=[];soname=None
    if dynamic:
        for t in dynamic.iter_tags():
            if t.entry.d_tag=='DT_NEEDED':needed.append(t.needed)
            if t.entry.d_tag=='DT_SONAME':soname=t.soname
    table=e.get_section_by_name('.dynsym')
    exports=set();imports=set();weak=set()
    if table:
        for s in table.iter_symbols():
            if not s.name:continue
            if s['st_shndx']=='SHN_UNDEF':
                (weak if s['st_info']['bind']=='STB_WEAK' else imports).add(s.name)
            elif s['st_info']['bind'] in ('STB_GLOBAL','STB_WEAK') and s['st_other']['visibility'] in ('STV_DEFAULT','STV_PROTECTED'):
                exports.add(s.name)
    return dict(bits=e.elfclass,machine=e['e_machine'],needed=needed,soname=soname,
                exports=exports,imports=imports,weak=weak)


def read_row(row,base):
    if row['source_kind']=='base':return base.read(row['destination'])
    if row['source_kind'] in ('donor','fallback'):return Path(row['source']).read_bytes()
    return None


def find_legacy_references(base,rows,name='libocg.so'):
    references=[];examined=0
    needles=[name.encode(),name.removeprefix('lib').removesuffix('.so').encode()]
    for row in rows:
        rel=row['destination']
        if rel.endswith('/'+name) or not base.exists(rel):continue
        data=base.read(rel);examined+=1
        if rel.endswith(('.apk','.jar')):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for item in z.infolist():
                    if not item.filename.endswith(('.dex','.so','.xml')):continue
                    if item.file_size>512*1024**2:raise ValueError('应用条目过大，不能完成历史引用审计')
                    raw=z.read(item)
                    # DEX loadLibrary("ocg") is a separate possible reference.
                    if needles[0] in raw or b'\x03ocg\x00' in raw:
                        references.append(rel+'!/'+item.filename)
        elif needles[0] in data or b'loadLibrary("ocg")' in data:references.append(rel)
    return dict(references=references,examined_files=examined,
        note='检查当前清单 ELF DT_NEEDED/dlopen 字符串及 APK/JAR 条目；不能证明不存在运行时拼接名字或模块外调用者。')


def dependency_audit(inputs,plan,generated,log=lambda s:None):
    """Inventory imports without flattening namespaces or claiming loadability."""
    base=Base(inputs.base);os4=Rom(inputs.os4);donor=Rom(inputs.donor)
    files={};errors=[];edges=[];found_cache={}
    try:
        for row in plan['files']:
            dest=row['destination']
            if not (dest.endswith('.so') or '/bin/' in dest):continue
            try:
                p=generated/dest
                data=p.read_bytes() if p.is_file() else read_row(row,base)
                if data is None:continue
                if not data.startswith(b'\x7fELF'):continue
                files[dest]=elf_summary(data)
            except Exception as e:errors.append(dict(file=dest,error=str(e)))
        def candidates(name,bits):
            key=(name,bits)
            if key in found_cache:return found_cache[key]
            result=[dict(path=d,origin='planned-module',bits=v['bits']) for d,v in files.items() if Path(d).name==name and v['bits']==bits]
            libdir='lib64' if bits==64 else 'lib'
            for part in ('system','system_ext','product','vendor','odm'):
                rel=f'{part}/{libdir}/{name}'
                # The running transplant uses target userspace + stock hardware.
                rom=donor if part in ('vendor','odm') else os4
                module_rel='system/'+rel if part!='system' else rel
                if module_rel in files:continue
                try:p=rom.find(rel)
                except FileNotFoundError:
                    # A valid Android /apex symlink may point into a compressed
                    # APEX not yet extracted on the PC. Keep it unresolved.
                    p=None
                if p:result.append(dict(path=str(p),origin='donor-hardware' if rom is donor else 'target-os',bits=bits))
            found_cache[key]=result
            return result
        for dest,info in files.items():
            for needed in info['needed']:
                found=candidates(needed,info['bits'])
                edges.append(dict(file=dest,needed=needed,candidates=found,
                    status='present-namespace-unverified' if found else 'unresolved-in-flat-partitions'))
        missing=[e for e in edges if not e['candidates']]
        summary=dict(elf_count=len(files),edge_count=len(edges),errors=errors,edges=edges,
            unresolved_names=sorted({e['needed'] for e in missing}),
            caveats=['未解包 APEX：libc/libm 等未找到不能直接判为缺库。',
                     '同名库存在不等于 linker namespace 放行；APK 私有 lib 不是全局搜索目录。',
                     '本审计不验证 C++ 类布局、符号版本或 dlopen 字符串依赖，不自动复制任何缺库。'])
        log(f'原生依赖清单：{len(files)} 个 ELF，{len(edges)} 条依赖，{len(summary["unresolved_names"])} 个库名需继续查 APEX/命名空间。')
        return summary
    finally:base.close()


def policy_symbols(text):
    # Comments must not create fictitious types.
    clean=re.sub(r';[^\n]*','',text)
    types=set(re.findall(r'\((?:type|typeattribute|typealias)\s+([^\s()]+)',clean))
    classes=set(re.findall(r'\(class\s+([^\s()]+)',clean))
    return types,classes


def policy_audit(inputs,base):
    os4,donor=Rom(inputs.os4),Rom(inputs.donor)
    types=set();classes=set();sources=[]
    for part in ['system','system_ext','product','vendor','odm']:
        rom=donor if part in ('vendor','odm') else os4
        name='plat' if part=='system' else part
        path=rom.find(f'{part}/etc/selinux/{name}_sepolicy.cil')
        if path:
            t,c=policy_symbols(path.read_text('utf-8',errors='replace'))
            types.update(t);classes.update(c);sources.append(str(path))
    unknown=[];unparsed=[];permissive=[];rules=0
    for number,line in enumerate(base.read('sepolicy.rule').decode('utf-8-sig').splitlines(),1):
        line=line.split('#',1)[0].strip()
        if not line:continue
        words=re.findall(r'[^\s{}]+',line);action=words[0];check=[];klass=None
        if action in ('allow','deny','auditallow','dontaudit') and len(words)>=5 and not any(x in line for x in ('{','}')):
            check=words[1:3];klass=words[3]
        elif action in ('allow','deny','auditallow','dontaudit') and len(words)>=5:
            # Current policy groups permissions, not sources/targets/classes.
            prefix=line.split('{',1)[0].split()
            if len(prefix)==4:check=words[1:3];klass=words[3]
            else:unparsed.append(dict(line=number,text=line));continue
        elif action in ('permissive','enforce') and len(words)==2:
            check=words[1:2]
            if action=='permissive':permissive+=check
        elif action=='typeattribute' and len(words)==3:check=words[1:3]
        else:unparsed.append(dict(line=number,text=line));continue
        rules+=1
        absent=[v for v in check if v!='*' and v not in types]
        if klass and klass!='*' and klass not in classes:absent.append('class:'+klass)
        if absent:unknown.append(dict(line=number,text=line,unknown=absent))
    return dict(sources=sources,known_type_count=len(types),parsed_rules=rules,
        unknown_rules=unknown,unsupported_syntax=unparsed,permissive_domains=permissive,
        caveats=['仅检查声明存在性；尚未编译合并策略，不能证明权限有效或不会导致启动故障。',
                 '原有宽容域为共享系统域，不代表仅授予相机包。原规则不删、不新加泛化放权。'])
