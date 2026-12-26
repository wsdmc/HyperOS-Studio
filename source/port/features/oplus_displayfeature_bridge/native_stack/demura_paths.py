"""Stage current vendor calibration readers; only edit individually proved NUL literals."""
from pathlib import Path
import math
import re
import xml.etree.ElementTree as ET

from apollo_paths import NEW, OLD, PANEL_KEY, SUFFIXES, TARGET, patch as apollo64
from configuration import property_rows
from demura_elf import Image, need, one

CORE = 'libsdmcore.so'
PLUGIN = 'libdemura_oem_plugin.so'
CM = '_ZN7android13ConfigMonitor'
DB = '_ZN7android13DbvgainConfig'
AP = '_ZN7android15ApolloXmlParser12parseXmlFileEv'
PLUS = '_ZNSt3__1plIcNS_11char_traitsIcEENS_9allocatorIcEEEENS_12basic_stringIT_T0_T1_EEPKS6_RKS9_'
CTOR = 'EP14IDemuraManagerNSt3__112basic_stringIcNS3_11char_traitsIcEENS3_9allocatorIcEEEE'
STEMS = {CORE: b'display_demura_config_v2_', PLUGIN: b'display_dbvgain_config_v2_'}


def in_function(refs, ins, register, what):
    addrs = {pc for pc, _, _, _ in ins}
    return one((pc for pc, reg in refs if pc in addrs and reg == register), what)


def next_call(image, ins, pos, span, expected):
    first = next(((pc,names) for pc,names in image.calls(ins) if pos < pc <= pos+span), None)
    need(first is not None and expected in first[1], 'Unexpected consumer call after ' + hex(pos) + ': ' + expected)
    return first[0]


def verify_apollo32(image, refs, addr, width):
    ins = image.proc(AP)
    pos = in_function(refs[addr], ins, 1, 'Apollo Thumb literal reader')
    need(refs[addr] == {(pos, 1)}, 'Unexpected shared reference to Thumb Apollo literal')
    i = next(i for i,item in enumerate(ins) if item[0] == pos)
    def ops(start,end):
        return [(mn,op) for _,_,mn,op in ins[start:end]]
    extra = width-32
    need(any(mn == 'movs' and op == 'r2, #' + hex(extra) for mn,op in ops(i-4,i)),
         'Changed Apollo overlap increment')
    tail = 'vld1.8' if width == 43 else 'vld1.16'
    need(ops(i+1,i+4) == [('vld1.8','{d16, d17}, [r1]!'), ('vld1.8','{d18, d19}, [r1], r2'),
                           (tail,'{d20, d21}, [r1]')], 'Unknown Thumb Apollo fixed-width reads')
    window = ops(i+4,i+18)
    expected = [('vst1.8','{d16, d17}, [r1]!'), ('vst1.8','{d18, d19}, [r1], r2'),
                ('vst1.8','{d20, d21}, [r1]!')]
    need(any(window[j:j+3] == expected for j in range(len(window)-2)) and ('strb','r4, [r1]') in window and
         any(mn in ('movs','mov.w') and op == 'r1, #'+hex(width) for mn,op in window),
         'Unknown Thumb Apollo copy/terminator/length')
    return {'literal_va':hex(addr),'reader_va':hex(pos),'width':width}


def patch(raw, bits, library):
    im = Image(raw, bits, library)
    directory = im.words((OLD,NEW), 'Demura standalone directory')
    stem, dot = [im.words((w,), w.decode())[2] for w in (STEMS[library], b'.xml')]
    target = directory[2]
    pair = ([im.words((OLD+s,NEW+s),s.decode()) for s in SUFFIXES]
            if library == CORE and bits == 32 else [])
    fmt = {w:im.words((w,),w.decode())[2] for w in (b'%s%s',b'%s%s%s')} if library == PLUGIN else {}
    protected = {address+i for word,_,address in [directory,*pair] for i in range(len(word))}
    starts = {address for _,_,address in [directory,*pair]}
    im.reject_data_aliases(protected)
    refs = im.xrefs(protected | {stem,dot,*fmt.values()})
    need(not any(refs[a] for a in protected-starts),'Unexpected shared suffix of a path literal')
    owner = CM if library == CORE else DB
    thread = im.proc(owner+'10threadLoopEv')
    watch = in_function(refs[target], thread, 1, 'inotify directory')
    next_call(im,thread,watch,24,'inotify_add_watch')
    need(any(owner+'12updateConfigEv' in names for _,names in im.calls(thread)), 'Monitor no longer invokes updateConfig')
    read = im.calls(im.proc(owner+'12updateConfigEv'))
    opening = ('_ZNSt3__114basic_ifstreamIcNS_11char_traitsIcEEEC1EPKcj' if library == CORE
               else '_ZNSt3__113basic_filebufIcNS_11char_traitsIcEEE4openEPKcj')
    need(any(opening in n and any(owner+'14parseXmlFileV2EPKc' in v for b,v in read if a<b)
             for a,n in read), 'No supported current XML open/parse chain')
    seen = {(watch,1)}
    if library == CORE:
        r = 0 if bits == 64 else 1
        for which in ('C1','C2'):
            ins = im.proc(CM+which+CTOR)
            fst = in_function(refs[stem], ins, r, 'Demura file stem')
            ext = in_function(refs[dot], ins, 1, 'Demura XML suffix')
            path = in_function(refs[target], ins, r, 'Demura directory concatenation')
            need(fst < ext < path, 'Unsupported Demura filename construction')
            next_call(im,ins,fst,24,PLUS)
            next_call(im,ins,path,24,PLUS)
            seen.add((path,r))
    else:
        ins = im.proc('set_panel_name.cfi')
        # Anchor this local body to the exported entry, even when the symbol table includes adjacent thunks.
        thunk = im.proc('set_panel_name')
        branch = next((op for _,_,mn,op in thunk if mn not in ('bti','nop')), '')
        need(branch.startswith('#') and int(branch[1:],0) == ins[0][0] and
             next(mn for _,_,mn,_ in thunk if mn not in ('bti','nop')) in ('b','b.w'),
             'Unexpected set_panel_name entry')
        r = 4 if bits == 64 else 0
        path = in_function(refs[target],ins,r,'DBV directory concatenation')
        fst = in_function(refs[stem],ins,4 if bits==64 else 2,'DBV filename stem')
        ext = in_function(refs[dot],ins,6 if bits==64 else 1,'DBV filename extension')
        f3 = in_function(refs[fmt[b'%s%s%s']],ins,3,'DBV filename format')
        f2 = in_function(refs[fmt[b'%s%s']],ins,3,'DBV directory format')
        snprintf = '_ZL8snprintfPcU17pass_object_size1' + ('m' if bits==64 else 'j') + 'PKcz'
        c1 = next_call(im,ins,max(fst,ext,f3),40,snprintf)
        c2 = next_call(im,ins,max(path,f2),40,snprintf)
        need(c1 < min(path,f2) and c2 > max(path,f2), 'Unsupported DBV filename construction')
        seen.add((path,r))
    need(seen == refs[target], 'Unsupported shared reference to standalone Demura directory')
    out = bytearray(raw)
    info = {'directory': 'already-patched' if directory[0] == NEW else 'patched',
            'directory_offset':directory[1], 'reader_vas':sorted(hex(a) for a,_ in seen)}
    if pair:
        states = [v == NEW+s for (v,_,_),s in zip(pair,SUFFIXES)]
        need(states[0] == states[1], 'Partially patched Thumb Apollo literal pair')
        info['apollo'] = 'already-patched' if states[0] else 'patched'
        info['apollo_readers'] = [verify_apollo32(im,refs,addr,len(value)) for value,_,addr in pair]
        for _,off,_ in pair:
            out[off:off+len(OLD)] = NEW
    out[directory[1]:directory[1]+len(OLD)] = NEW
    return bytes(out), info


def panel_files(stage, coloros, panel, libraries, has_core32):
    names = {lib:STEMS[lib].decode()+panel+'.xml' for lib in libraries}
    if has_core32:
        names['apollo'] = 'display_apollo_list_'+panel+'.xml'
    outputs = {}
    for lib,name in names.items():
        rel = 'vendor/etc/'+name
        need(rel not in stage.files,'Conflicting staged panel XML: '+rel)
        dst = stage.target(rel)
        need(dst.is_file(),'Missing merged panel XML: '+rel)
        data = dst.read_bytes()
        stock = stage.observe_external(coloros/'my_product/vendor/etc'/name)
        need(stock.read_bytes()==data, 'Current ColorOS and merged panel XML differ: '+rel)
        # The baseline may retain a my_product *source* tree after merging it into vendor;
        # its host directory is not a partition in this port's output image contract.
        mid = stage.target('my_product/'+rel)
        need(not mid.exists() or mid.read_bytes()==data, 'Intermediate panel XML differs: '+rel)
        try:
            root = ET.fromstring(data)
        except ET.ParseError as err:
            raise ValueError('Malformed panel XML: '+rel) from err
        if lib == CORE:
            need(root.tag=='root' and (root.findtext('version') or '').strip().isdigit() and
                 (root.findtext('enable') or '').strip()=='true' and
                 all(root.find(t+'/bind_point') is not None and
                     all((x.text or '').strip().isdigit() and all(x.get(k,'').isdigit() for k in ('id','bin_id'))
                         for x in root.findall(t+'/bind_point')) for t in ('pwm_bind_points','dc1_bind_points','dc2_bind_points')),
                 'Unsupported Demura v2 calibration: '+rel)
        elif lib == PLUGIN:
            groups = root.findall('dbv_gain_mode')
            bins = root.findall('bin_dbv')
            need(root.tag=='root' and (root.findtext('version') or '').strip().isdigit() and
                 bins and all(x.get('id','').isdigit() and (x.text or '').strip().isdigit() for x in bins) and
                 groups and {g.get('mode') for g in groups}=={'pwm','dc1','dc2'} and
                 all(g.findall('dbv_gain_fps') for g in groups),
                 'Unsupported DBV gain calibration: '+rel)
            for fps in root.findall('dbv_gain_mode/dbv_gain_fps'):
                rows = fps.findall('dbv_gain')
                need(fps.get('fps','').isdigit() and rows and
                     all(x.get('id','').isdigit() and x.get('dbv','').isdigit() for x in rows),
                     'Unsupported DBV brightness rows: '+rel)
                for row in rows:
                    values = row.findall('gain') or row.findall('scale')
                    need(len(values)==3 and {x.get('sub') for x in values}=={'r','g','b'} and
                         all(all(math.isfinite(float(v)) for v in (x.text or '').split(',')) for x in values),
                         'Unsupported DBV gain channels: '+rel)
        else:
            need(root.tag=='filter-conf' and len(root.findall('filter-name'))==1 and
                 (root.findtext('filter-name') or '').strip()=='display_apollo_list' and
                 (root.findtext('isOpen') or '').strip()=='1' and
                 root.find("./Levels[@apollo='primary']/Level") is not None,'Unsupported Apollo panel XML: '+rel)
        outputs[lib] = rel
    return outputs


def stage_demura_paths(stage, profile, coloros):
    name = property_rows(profile.read_text(encoding='utf8'),(PANEL_KEY,)).get(PANEL_KEY)
    if name is None:
        return {'status':'not-selected'}
    panel = re.fullmatch(r'display_apollo_list_([A-Za-z0-9_]+)\.xml',name)
    need(panel is not None,'Invalid panel filename in display profile')
    records, targets, plans = {}, [], []
    for abi,bits in (('lib',32),('lib64',64)):
        for lib in (CORE,PLUGIN):
            rel = 'vendor/'+abi+'/'+lib
            src = stage.target(rel)
            if not src.is_file():
                records[rel] = {'status':'missing-target'}
                stage.warnings.append('Missing current display library: '+rel)
            else:
                targets.append((rel,bits,lib,src))
    xmls = panel_files(stage,coloros,panel[1],{lib for _,_,lib,_ in targets},
                       any(bits==32 and lib==CORE for _,bits,lib,_ in targets))
    for rel,bits,lib,src in targets:
        disk = src.read_bytes()
        prior = stage.files.get(rel)
        if prior is not None:
            need(rel==TARGET,'Conflicting existing staged display library: '+rel)
            raw = Path(prior['candidate']).read_bytes()
            # Only compose changes proven to be the preceding current-ROM Apollo step.
            expected, state, _ = apollo64(disk)
            need(state=='patched' and raw==expected,'Staged core is not the exact current Apollo result')
        else:
            raw = disk
        after,info = patch(raw,bits,lib)
        info.update(status='patched' if after!=raw else 'already-patched', xml=xmls[lib])
        if lib==CORE and bits==32:
            info['apollo_xml'] = xmls['apollo']
        records[rel] = info
        if after != raw:
            reason = (prior['reason']+'; ' if prior else '') + 'Resolve current '+lib+' panel configuration paths'
            plans.append((rel,after,reason))
    # A failed reader/ABI/XML cannot publish any new candidate from this stage.
    for rel,after,reason in plans:
        stage.file(rel,after,reason)
    return {'status':'checked','panel':panel[1],'targets':records}
