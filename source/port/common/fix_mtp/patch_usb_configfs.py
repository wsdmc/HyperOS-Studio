#!/usr/bin/env python3
"""Locally split current MTP/PTP configfs actions, retaining all unrelated text.

The vendor FunctionFS link actions are verified from the current vendor RC.
CLI writes additionally verify the current tree's recursive import order.
Only three independent actions may be restored from the invocation's base RC.
The complete donor ramdump layout may use an early-init default selector;
partial migrations and other references/writers of that selector are rejected.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import tempfile

class Unsupported(ValueError):
    pass

def require(value, description):
    if not value:
        raise Unsupported(description)

@dataclass
class Action:
    start: int
    end: int
    header: str
    props: dict[str, str]
    events: tuple[str, ...]
    commands: list[tuple[str, tuple[str, ...]]]
    raw: str

def parse(text: str) -> list[Action]:
    lines = text.splitlines(keepends=True)
    offsets = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    heads = [i for i,line in enumerate(lines)
             if re.match(r'^(on|service|import)\s', line)]
    result = []
    for position,index in enumerate(heads):
        if not re.match(r'^on\s', lines[index]):
            continue
        limit = heads[position+1] if position+1 < len(heads) else len(lines)
        # RC comments/blanks adjacent to another action remain outside edits.
        last = index
        commands = []
        for j in range(index+1, limit):
            value = lines[j].strip()
            if not value or value.startswith('#'):
                continue
            require(lines[j][0].isspace(), 'Unsupported top-level line inside action')
            require(not value.endswith('\\'), 'Continued action commands unsupported')
            words = tuple(shlex.split(value, comments=True, posix=True))
            require(words, 'Empty action command')
            commands.append((lines[j], words))
            last = j
        header = lines[index].rstrip('\r\n')
        require(not header.endswith('\\'), 'Continued action trigger unsupported')
        require('#' not in header, 'Inline trigger comments unsupported')
        pieces = re.split(r'\s+&&\s+', re.sub(r'^on\s+', '', header).strip())
        props = {}
        events = []
        for piece in pieces:
            if piece.startswith('property:'):
                key, separator, value = piece[9:].partition('=')
                require(separator and key and value, 'Malformed property trigger')
                require(key not in props, 'Duplicate property trigger')
                props[key] = value
            else:
                require(re.fullmatch(r'[A-Za-z0-9_-]+',piece), 'Unsupported event trigger')
                events.append(piece)
        require(len(events)<=1, 'Multiple event triggers')
        start, end = offsets[index], offsets[last]+len(lines[last])
        result.append(Action(start,end,header,props,tuple(events),commands,text[start:end]))
    return result

MODES = ('mtp', 'mtp,adb', 'ptp', 'ptp,adb')
RAMDUMP_BOOT = 'ro.boot.ramdump'
RAMDUMP_SELECTOR = 'sys.usb.config.ramdump'
RAMDUMP_DEFAULT = '${ro.boot.ramdump:-disable}'

def selector_references(text):
    """Find active selector references without treating comments as markers."""
    pattern = r'(?<![A-Za-z0-9_.-])'+re.escape(RAMDUMP_SELECTOR)+r'(?![A-Za-z0-9_.-])'
    count=0
    for line in text.splitlines():
        if RAMDUMP_SELECTOR not in line:continue
        words=shlex.split(line,comments=True,posix=True)
        count+=len(re.findall(pattern,' '.join(words)))
    return count

def ramdump_layout(system, actions, vendor):
    """Identify an entire original or normalized partition before editing it."""
    require(not selector_references(vendor), 'Additional ramdump selector reference/writer in vendor')
    gated=[a for a in actions if RAMDUMP_BOOT in a.props or RAMDUMP_SELECTOR in a.props]
    if not gated:
        require(not selector_references(system), 'Ramdump selector exists without a complete partition')
        return None
    require(all(a.props.get('sys.usb.config') in ('mtp','mtp,adb') and
                a.props.get('sys.usb.configfs')=='1' and binder(a) and not a.events for a in gated),
            'Ramdump gate outside the supported MTP binding partition')
    keys={key for a in gated for key in (RAMDUMP_BOOT,RAMDUMP_SELECTOR) if key in a.props}
    require(len(keys)==1, 'Partially migrated ramdump partition')
    key=next(iter(keys))
    require({a.props['sys.usb.config'] for a in gated}=={'mtp','mtp,adb'},
            'Incomplete ramdump partition across MTP modes')
    if key==RAMDUMP_BOOT:
        require(not selector_references(system), 'Original ramdump partition has a selector reference/writer')
    else:
        require(len(gated)==8, 'Normalized ramdump partition must contain all eight binding actions')
        initializers=[a for a in actions if any(len(w)>1 and w[:2]==('setprop',RAMDUMP_SELECTOR)
                                              for _,w in a.commands)]
        require(len(initializers)==1, 'Missing/duplicate ramdump selector initializer')
        initializer=initializers[0]
        require(initializer.start==0 and initializer.events==('early-init',) and not initializer.props and
                [w for _,w in initializer.commands]==[('setprop',RAMDUMP_SELECTOR,RAMDUMP_DEFAULT)],
                'Unknown ramdump selector initializer; expected the first early-init action')
        require(selector_references(system)==len(gated)+1,
                'Additional ramdump selector reference/writer in system')
    return key

def normalize_ramdump(system, newline):
    """Migrate only eight already validated binding gates, preserving commands."""
    gated=[a for a in parse(system) if RAMDUMP_BOOT in a.props]
    require(len(gated)==8, 'Ramdump normalization requires all eight validated binding actions')
    edits=[]
    for action in gated:
        require(action.props.get('sys.usb.config') in ('mtp','mtp,adb') and
                action.props[RAMDUMP_BOOT] in ('disable','enable'), 'Unknown ramdump normalization target')
        header=action.header.replace('property:'+RAMDUMP_BOOT+'=', 'property:'+RAMDUMP_SELECTOR+'=')
        first_end=action.raw.find('\n')+1
        require(first_end>0, 'Ramdump action header has no newline')
        edits.append((action.start,action.end,header+newline+action.raw[first_end:]))
    for first,last,content in sorted(edits,reverse=True):
        system=system[:first]+content+system[last:]
    return ('on early-init'+newline+'    setprop '+RAMDUMP_SELECTOR+' '+RAMDUMP_DEFAULT+newline+newline+system)

def binder(action):
    return any(words[0]=='symlink' or (words[0]=='write' and words[1].endswith('/UDC'))
               or (words[0]=='setprop' and words[1]=='sys.usb.state')
               for _,words in action.commands if len(words)>1)

def global_config_binder(action):
    """Inner function descriptors (such as UVC) do not bind a composition."""
    for _,words in action.commands:
        if len(words)<2:continue
        if words[0]=='write' and words[1].endswith('/UDC'):return True
        if words[:2]==('setprop','sys.usb.state'):return True
        if words[0]=='symlink' and len(words)==3 and re.search(
                r'/usb_gadget/[^/]+/(?:configs/[^/]+/f[0-9]+|os_desc/[^/]+)$',words[2]):return True
    return False

def usb_effect(action):
    for _,words in action.commands:
        if len(words)<2:continue
        command,path=words[:2]
        if command in ('symlink','rm','rmdir') and '/usb_gadget/' in path:return True
        if command=='write' and '/usb_gadget/' in path and (path.endswith('/UDC') or path.endswith('/configuration')):return True
        if command=='setprop' and path in ('sys.usb.state','vendor.usb.use_ffs_mtp'):return True
    return False

def expected_properties(mode, selector=None, ramdump=None, ramdump_property=RAMDUMP_BOOT):
    expected = {'sys.usb.config':mode, 'sys.usb.configfs':'1'}
    if ',adb' in mode:
        expected['sys.usb.ffs.ready']='1'
    if selector is not None:
        expected['vendor.usb.use_ffs_mtp']=selector
    if ramdump is not None:
        expected[ramdump_property]=ramdump
    return expected

def validate_binding(action, mode, ffs=False, *, ramdump=None, ramdump_property=RAMDUMP_BOOT):
    """Verify the exact local command sequence; return removable link text."""
    require(not action.events, 'Binding action has an unsupported event gate')
    selector = action.props.get('vendor.usb.use_ffs_mtp')
    require(action.props==expected_properties(mode, selector, ramdump, ramdump_property), 'Unknown binding trigger conditions')
    words = [w for _,w in action.commands]
    require(len(words) >= 3, 'Truncated binding action')
    configuration, bind, state = words[0], words[-2], words[-1]
    require(len(configuration)==3 and configuration[0]=='write', 'Expected configuration write')
    value = re.fullmatch(r'(/config/usb_gadget/[^/]+/configs/[^/]+)/strings/[^/]+/configuration',configuration[1])
    require(value is not None, 'Unsupported gadget configuration path')
    config_path = value[1]
    gadget = config_path.split('/configs/')[0]
    require(configuration[2]==mode.replace(',','_'), 'Configuration label changed')
    require(bind==('write',gadget+'/UDC','${sys.usb.controller}'), 'Unknown UDC binding')
    require(state==('setprop','sys.usb.state','${sys.usb.config}'), 'State assignment changed')
    links = words[1:-2]
    if ffs:
        require(not links, 'FunctionFS system binding must not write links')
        return gadget, config_path, set()
    function = mode.split(',')[0]
    require(len(links)==(2 if ',adb' in mode else 1), 'Unexpected legacy function links')
    require(len(links[0])==3 and links[0][0]=='symlink' and
            re.fullmatch(re.escape(gadget+'/functions/'+function)+r'\.gs[0-9]+',links[0][1]) and
            links[0][2]==config_path+'/f1', 'Legacy function link changed')
    if ',adb' in mode:
        require(links[1]==('symlink',gadget+'/functions/ffs.adb',config_path+'/f2'), 'ADB function link changed')
    return gadget, config_path, {raw for raw,w in action.commands if w in links}

def validate_ramdump_pair(actions, mode, legacy, gadget, config_path, ramdump_property=RAMDUMP_BOOT):
    """Retain only the known self-contained MTP mass-storage diagnostic pair."""
    require(len(actions)==2, 'Incomplete ramdump diagnostic pair: '+mode)
    selectors={a.props.get('vendor.usb.use_ffs_mtp'):a for a in actions}
    require(set(selectors)=={'0','1'}, 'Unknown ramdump diagnostic pair: '+mode)
    configuration=legacy.commands[0][1][1]
    legacy_function=legacy.commands[1][1][1]
    for selector,action in selectors.items():
        require(not action.events and action.props==expected_properties(mode,selector,'enable',ramdump_property),
                'Unknown ramdump diagnostic trigger: '+mode)
        expected=[('write',configuration,'mtp_msc_adb' if ',adb' in mode else 'mtp_msc')]
        expected.extend(('rm',config_path+'/f'+str(index)) for index in range(1,6))
        expected.extend([
            ('write',gadget+'/idVendor','0x2717'),
            ('write',gadget+'/idProduct','0xff68' if ',adb' in mode else '0xff60'),
            ('write',gadget+'/functions/mass_storage.0/lun.0/file','/dev/block/bootdevice/by-name/ramdump'),
            ('symlink',legacy_function if selector=='0' else gadget+'/functions/ffs.mtp',config_path+'/f1'),
            ('symlink',gadget+'/functions/mass_storage.0',config_path+'/f2'),
        ])
        if ',adb' in mode:
            expected.append(('symlink',gadget+'/functions/ffs.adb',config_path+'/f3'))
        expected.extend([('write',gadget+'/UDC','${sys.usb.controller}'),
                         ('setprop','sys.usb.state','${sys.usb.config}')])
        require([w for _,w in action.commands]==expected,
                'Ramdump diagnostic command structure changed: '+mode)

def validate_vendor(vendor, mode, gadget, config_path):
    vendor_actions = parse(vendor)
    candidates = [a for a in vendor_actions if
                  a.props.get('sys.usb.config')==mode and
                  a.props.get('vendor.usb.use_ffs_mtp')=='1' and
                  a.props.get('sys.usb.configfs')=='1' and binder(a)]
    require(len(candidates)==1, 'Expected one current vendor FunctionFS link action: '+mode)
    action=candidates[0]
    require(action.props=={'sys.usb.config':mode, 'vendor.usb.use_ffs_mtp':'1',
                           'sys.usb.configfs':'1'} and not action.events,
            'Unknown current vendor FunctionFS trigger: '+mode)
    commands=[w for raw,w in action.commands]
    expected=[('symlink',gadget+'/functions/ffs.'+mode.split(',')[0],config_path+'/f1')]
    if ',adb' in mode:
        expected.append(('symlink',gadget+'/functions/ffs.adb',config_path+'/f2'))
    expected.append(('symlink',config_path,gadget+'/os_desc/'+config_path.rsplit('/',1)[1]))
    require(commands==expected, 'Current vendor FunctionFS action structure changed: '+mode)
    for other in vendor_actions:
        if other is action or other.props.get('sys.usb.config')!=mode:
            continue
        if other.props.get('sys.usb.configfs','1') not in ('1','*') or not binder(other):
            continue
        # Current ungated vendor actions set VID/PID and OS descriptors. They
        # may run for either branch, but may not link f1/f2 or bind the UDC.
        allowed={('symlink',config_path,gadget+'/os_desc/'+config_path.rsplit('/',1)[1])}
        require(other.props=={'sys.usb.config':mode,'sys.usb.configfs':'1'} and not other.events and
                all(w in allowed or (len(w)==3 and w[0]=='write' and
                    w[1] in (gadget+'/idVendor',gadget+'/idProduct'))
                    for _,w in other.commands), 'Additional overlapping vendor binding: '+mode)
    # Confirm the functions and mounts are available in the current vendor RC.
    setup=[a for a in vendor_actions if a.events==('zygote-start',) and
           a.props.get('vendor.usb.use_ffs_mtp')=='1']
    require(len(setup)==1,'Expected one current FunctionFS preparation action')
    require(setup[0].props=={'vendor.usb.use_ffs_mtp':'1'},
            'Unknown current FunctionFS preparation trigger')
    setup_commands=[w for raw,w in setup[0].commands]
    for function in ('mtp','ptp'):
        require(any(w[:2]==('mkdir',gadget+'/functions/ffs.'+function) for w in setup_commands),
                'Current vendor FunctionFS function creation missing')
        require(any(len(w)>=4 and w[:4]==('mount','functionfs',function,'/dev/usb-ffs/'+function)
                    for w in setup_commands), 'Current vendor FunctionFS mount missing')

def add_selector(action, selector, newline):
    header=action.header+' && property:vendor.usb.use_ffs_mtp='+selector
    first_end=action.raw.find('\n')+1
    require(first_end>0,'Action header has no newline')
    return header+newline+action.raw[first_end:]

def transform(system: str, vendor: str, base: str|None=None, *, import_order=None):
    if import_order is not None:
        require(isinstance(import_order,dict) and import_order.get('verified') is True and
                import_order.get('vendor_before_system') is True,'Invalid import-order evidence')
    actions=parse(system)
    ramdump_property=ramdump_layout(system,actions,vendor)
    for label,source in (('system',actions),('vendor',parse(vendor))):
        require(not any(a.props.get('sys.usb.configfs','1') in ('1','*') and
                        ((a.props.get('sys.usb.config')=='*' and binder(a)) or
                         (a.props.get('sys.usb.config') is None and not a.events and global_config_binder(a)))
                        for a in source), 'Overlapping global/wildcard binding in '+label)
    require(not any(a.props.get('sys.usb.config') in MODES and
                    a.props.get('sys.usb.configfs','1') in ('1','*') and binder(a) and
                    a.props.get('sys.usb.configfs')!='1' for a in actions),
            'Overlapping system binding without exact configfs gate')
    newline='\r\n' if '\r\n' in system else '\n'
    edits=[]
    report={'changed':False,'modes':[],'restored_actions':[],
            'base_restoration':'not_requested' if base is None else 'checked',
            'runtime_verified':False,
            'import_order':import_order if import_order is not None else 'not_checked_content_api'}
    report['ramdump_selector']={
        'state':('not_present' if ramdump_property is None else
                 'already_normalized' if ramdump_property==RAMDUMP_SELECTOR else 'normalized'),
        'property':RAMDUMP_SELECTOR if ramdump_property is not None else None,
        'boot_property':RAMDUMP_BOOT if ramdump_property is not None else None,
        'initializer_event':'early-init' if ramdump_property is not None else None,
        'empty_or_missing':'disable' if ramdump_property is not None else 'not_applicable',
        'disable':'normal_binding' if ramdump_property is not None else 'not_applicable',
        'enable':'preserved_diagnostic_binding' if ramdump_property is not None else 'not_applicable',
        'unknown':'no_mtp_binding' if ramdump_property is not None else 'not_applicable',
        'binding_actions':8 if ramdump_property is not None else 0,
    }
    for mode in MODES:
        candidates=[a for a in actions if a.props.get('sys.usb.config')==mode and
                    a.props.get('sys.usb.configfs')=='1' and binder(a)]
        require(candidates, 'Current binding missing: '+mode)
        ramdump=None;diagnostics=[]
        if ramdump_property is not None and mode in ('mtp','mtp,adb'):
            # This donor's normal and diagnostic MTP layouts are disjoint.
            # Do not treat additional or ungated writers as harmless duplicates.
            require(mode in ('mtp','mtp,adb') and
                    all(a.props.get(ramdump_property) in ('disable','enable') for a in candidates),
                    'Unknown/overlapping ramdump partition: '+mode)
            require(not any(a.props.get('sys.usb.config') in (None,mode,'*') and
                            a.props.get('sys.usb.configfs','1') in ('1','*') and
                            usb_effect(a) and not binder(a) and
                            not (a.events and a.props.get('sys.usb.config') is None) for a in actions),
                    'Additional overlapping ramdump USB writer: '+mode)
            diagnostics=[a for a in candidates if a.props[ramdump_property]=='enable']
            candidates=[a for a in candidates if a.props[ramdump_property]=='disable']
            require(candidates and len(diagnostics)==2,'Incomplete ramdump partition: '+mode)
            ramdump='disable'
        if len(candidates)==1:
            action=candidates[0]
            require('vendor.usb.use_ffs_mtp' not in action.props,
                    'Incomplete legacy/FunctionFS pair: '+mode)
            gadget,config_path,remove=validate_binding(action,mode,ramdump=ramdump,
                                                     ramdump_property=ramdump_property)
            validate_vendor(vendor,mode,gadget,config_path)
            legacy=add_selector(action,'0',newline)
            ffs=add_selector(action,'1',newline)
            ffs=''.join(line for line in ffs.splitlines(keepends=True) if line not in remove)
            edits.append((action.start,action.end,legacy+newline+ffs))
            report['modes'].append({'mode':mode,'state':'split','gadget':gadget})
            legacy_action=action
        else:
            require(len(candidates)==2,'Duplicate/ambiguous binding actions: '+mode)
            selectors={a.props.get('vendor.usb.use_ffs_mtp'):a for a in candidates}
            require(set(selectors)=={'0','1'}, 'Unknown binding pair: '+mode)
            gadget,config_path,_=validate_binding(selectors['0'],mode,ramdump=ramdump,
                                                  ramdump_property=ramdump_property)
            ffs_gadget,ffs_config,_=validate_binding(selectors['1'],mode,ffs=True,ramdump=ramdump,
                                                     ramdump_property=ramdump_property)
            require((gadget,config_path)==(ffs_gadget,ffs_config),'Pair gadget mismatch')
            validate_vendor(vendor,mode,gadget,config_path)
            report['modes'].append({'mode':mode,'state':'already_split','gadget':gadget})
            legacy_action=selectors['0']
        if diagnostics:
            validate_ramdump_pair(diagnostics,mode,legacy_action,gadget,config_path,ramdump_property)
            report['modes'][-1]['preserved_ramdump_actions']=len(diagnostics)
        # The independent ADB-start action is retained and verified, never gated
        # on use_ffs_mtp. Descriptors are prepared in system_server, not gated
        # on MtpService being running (which would create a dependency cycle).
        if ',adb' in mode:
            starters=[a for a in actions if a.props=={'sys.usb.config':mode,'sys.usb.configfs':'1'} and
                      not a.events and [w for _,w in a.commands]==[('start','adbd')]]
            require(len(starters)==1,'Expected current independent ADB start: '+mode)
    output=system
    for first,last,content in sorted(edits,reverse=True):
        output=output[:first]+content+output[last:]
    if ramdump_property==RAMDUMP_BOOT:
        output=normalize_ramdump(output,newline)
    if base is not None:
        output,restored=restore_actions(output,base,newline)
        report['restored_actions']=restored
    report['changed']=output!=system
    # Reparse all modes before returning bytes. Structural pairs are markers;
    # no comments or historical cached files are needed for idempotence.
    if report['changed']:
        repeat,again=transform(output,vendor,None)
        require(repeat==output and not again['changed'],'Failed structural idempotence check')
    return output,report

RESTORE_KEYS=(
    {'sys.usb.config':'adb','sys.usb.configfs':'2'},
    {'sys.usb.config':'*','sys.usb.configfs':'2'},
    {'sys.usb.config':'rndis,adb','sys.usb.configfs':'1'},
)

def restore_actions(system, base, newline):
    """Restore only the three independent actions lost by the old template."""
    current=parse(system);original=parse(base);append=[];restored=[]
    for key in RESTORE_KEYS:
        sources=[a for a in original if a.props==key and not a.events]
        require(len(sources)==1,'Expected one trusted base restoration source: '+str(key))
        source=sources[0]
        commands=[w for _,w in source.commands]
        if key['sys.usb.config']=='*':
            require(len(commands)==1 and len(commands[0])>=3 and
                    commands[0][0]=='write' and commands[0][1]=='/dev/kmsg' and
                    '${sys.usb.config}' in ''.join(commands[0][2:]), 'Unknown configfs2 diagnostic action')
        else:
            require(commands==[('start','adbd')],'Unknown standalone ADB start action')
        targets=[a for a in current if a.props==key and not a.events]
        require(len(targets)<=1,'Duplicate restoration target')
        if targets:
            require([w for _,w in targets[0].commands]==commands,'Existing standalone action conflicts with current base')
            continue
        require(not any(a.props.get('sys.usb.config')==key['sys.usb.config'] and
                        a.props.get('sys.usb.configfs')==key['sys.usb.configfs'] and
                        set(key).issubset(a.props) for a in current),
                'Conditionally modified standalone action requires review')
        append.append(source.raw.replace('\r\n','\n').replace('\n',newline))
        restored.append(source.header)
    if append:
        # Never trim existing bytes, including trailing newlines/comments.
        separator = newline if system.endswith('\n') else newline+newline
        system=system+separator+newline.join(append)
    return system,restored

def validate_import_order(system_rc, vendor_rc):
    """Return current-tree evidence; reject unknown or unsafe USB import order.

    Hardware is inferred only from a unique existing importer of the supplied
    vendor RC, never from a hardcoded device name. The caller must use this
    evidence immediately with the same tree; it is not a portable certificate.
    """
    system_rc=safe_path(system_rc,True);vendor_rc=safe_path(vendor_rc,True)
    require(tuple(system_rc.parts[-6:-1])==('system','system','etc','init','hw'),
            'Cannot infer current project from system RC path')
    project=system_rc.parents[5]
    require(vendor_rc.parents[4]==project and
            tuple(vendor_rc.parts[-5:-1])==('vendor','etc','init','hw'),
            'Vendor RC is outside the current project')
    root=safe_path(system_rc.parent/'init.rc',True)
    def imports(path):
        result=[]
        for number,line in enumerate(path.read_text(encoding='utf-8').splitlines(),1):
            if re.match(r'^\s*import\s',line):
                words=shlex.split(line,comments=True)
                require(len(words)==2 and not line.rstrip().endswith('\\'),
                        'Unknown import syntax: '+str(path))
                result.append((number,words[1]))
        return result
    def runtime_path(path):
        require(path.startswith('/') and '..' not in path.split('/'), 'Unsafe init import path')
        relative=path.lstrip('/')
        if relative.startswith('system/'):
            return project/'system'/relative
        if relative.split('/')[0] in ('vendor','odm','product','system_ext'):
            return project/relative
        return project/'system'/relative
    vendor_runtime='/'+vendor_rc.relative_to(project).as_posix()
    hardware=[]
    for path in sorted(vendor_rc.parent.glob('init.*.rc')):
        if any(target==vendor_runtime for _,target in imports(safe_path(path,True))):
            hardware.append(path.name[len('init.'):-len('.rc')])
    require(len(hardware)==1,'Cannot uniquely resolve current hardware USB importer')
    variables={'ro.hardware':hardware[0]}
    # These bootstrap properties may be supplied by the boot image instead.
    # A current-tree value is useful evidence; conflicting values need review.
    properties={}
    for relative in ('system/system/build.prop','vendor/build.prop','odm/etc/build.prop',
                     'product/etc/build.prop','system_ext/etc/build.prop'):
        path=project/relative
        if not path.exists():continue
        for line in safe_path(path,True).read_text(encoding='utf-8').splitlines():
            key,separator,value=line.partition('=')
            if separator and key in ('ro.hardware','ro.zygote','ro.boot.init_rc'):
                require(key not in properties or properties[key]==value,'Conflicting bootstrap property: '+key)
                properties[key]=value
    require(properties.get('ro.hardware',hardware[0])==hardware[0],
            'Current hardware property conflicts with USB importer')
    require(properties.get('ro.boot.init_rc','') in ('','/system/etc/init/hw/init.rc'),
            'Custom boot init RC requires import review')
    variables.update(properties)
    parsed=[];missing=[];stack=[];edges=[]
    def walk(path):
        if not path.exists() and not path.is_symlink():
            missing.append(str(path));return
        path=safe_path(path,True)
        require(path not in stack,'Init import cycle')
        stack.append(path);parsed.append(path)
        for number,target in imports(path):
            expanded=target
            for variable in re.findall(r'\$\{([^}]+)\}',target):
                if variable not in variables:
                    # Inspect all current candidates of a dynamic import. A
                    # second USB writer in any candidate must not be guessed away.
                    pattern=re.sub(r'\$\{[^}]+\}','*',target)
                    matches=sorted(runtime_path(pattern).parent.glob(runtime_path(pattern).name))
                    if not matches:
                        missing.append('unresolved/no current candidates: '+target)
                    for match in matches:
                        edges.append((str(path),number,str(match)));walk(match)
                    break
                expanded=expanded.replace('${'+variable+'}',variables[variable])
            else:
                destination=runtime_path(expanded)
                edges.append((str(path),number,str(destination)));walk(destination)
        stack.pop()
    walk(root)
    # Android init parses each partition's flat etc/init directory after the
    # root import closure. Include those later actions when checking conflicts.
    for partition in ('system','system_ext','vendor','odm','product'):
        directory=runtime_path('/'+partition+'/etc/init')
        if directory.is_dir():
            for path in sorted(directory.glob('*.rc')):walk(path)
    require(parsed.count(system_rc)==1 and parsed.count(vendor_rc)==1,
            'USB RC import missing or duplicated')
    require(parsed.index(vendor_rc)<parsed.index(system_rc),
            'Vendor FunctionFS links must be imported before system UDC binding')
    for path in parsed:
        if path in (system_rc,vendor_rc):continue
        content=path.read_text(encoding='utf-8')
        require(not selector_references(content),
                'Additional ramdump selector reference/writer in init closure: '+str(path))
        # Avoid constraining unrelated init syntax. Only USB command carriers
        # need the strict action parser and overlap check.
        if not re.search(r'^\s*(?:symlink|write|setprop|rm|rmdir)\s+.*(?:usb_gadget|sys\.usb\.|vendor\.usb\.use_ffs_mtp)',content,re.M):
            continue
        for action in parse(content):
            config=action.props.get('sys.usb.config')
            possible_mode=config in (*MODES,'*') or (config is None and not action.events)
            if possible_mode and action.props.get('sys.usb.configfs','1') in ('1','*'):
                require(not usb_effect(action),'Additional overlapping USB writer: '+str(path))
    return {'verified':True,'hardware_importer':hardware[0],
            'vendor_before_system':True,'root_rc':str(root),
            'vendor_rc':str(vendor_rc),'system_rc':str(system_rc),
            'usb_parse_order':[str(path) for path in parsed if path in (vendor_rc,system_rc)],
            'missing_optional_imports':missing}

def safe_path(path, existing=False):
    path=Path(os.path.abspath(path))
    for part in (path,*path.parents):
        try:info=part.lstat()
        except FileNotFoundError:continue
        require(not stat.S_ISLNK(info.st_mode) and
                not getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400),
                'Symlink/reparse path unsupported: '+str(part))
    if path.exists():
        info=path.stat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'Expected unaliased regular file')
    elif existing:
        raise Unsupported('Input file missing: '+str(path))
    return path

def samefile(first,second):
    return first==second or (first.exists() and second.exists() and os.path.samefile(first,second))

def write_atomic(path,data,attributes):
    path.parent.mkdir(parents=True,exist_ok=True)
    descriptor,name=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
    temporary=Path(name)
    try:
        with os.fdopen(descriptor,'wb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        if hasattr(os,'chown'):os.chown(temporary,attributes.st_uid,attributes.st_gid)
        os.chmod(temporary,stat.S_IMODE(attributes.st_mode))
        os.replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--system-rc',required=True,type=Path)
    parser.add_argument('--vendor-rc',required=True,type=Path)
    parser.add_argument('--base-rc',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--in-place',action='store_true')
    parser.add_argument('--report',type=Path)
    args=parser.parse_args()
    try:
        require(not(args.output and args.in_place),'Choose one output mode')
        system=safe_path(args.system_rc,True);vendor=safe_path(args.vendor_rc,True)
        base=safe_path(args.base_rc,True) if args.base_rc else None
        output=system if args.in_place else safe_path(args.output) if args.output else None
        report_path=safe_path(args.report) if args.report else None
        if output and not args.in_place:
            require(all(not samefile(output,p) for p in (system,vendor,base) if p),'Output aliases an input')
        if args.in_place:
            require(not samefile(system,vendor) and (not base or not samefile(system,base)),'In-place aliases reference')
        if report_path:
            require(all(not samefile(report_path,p) for p in (system,vendor,base,output) if p),'Report aliases input/output')
        text=system.read_bytes().decode('utf-8')
        order=validate_import_order(system,vendor)
        updated,report=transform(text,vendor.read_bytes().decode('utf-8'),base.read_bytes().decode('utf-8') if base else None,
                                 import_order=order)
        if output and (not args.in_place or updated!=text):
            write_atomic(output,updated.encode('utf-8'),system.stat())
        report.update(system_rc=str(system),vendor_rc=str(vendor),base_rc=str(base) if base else None,
                      output=str(output) if output else None)
        if report_path:
            report_path.parent.mkdir(parents=True,exist_ok=True)
            report_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2))
    except (OSError,ValueError) as error:
        print('USB configfs patch rejected: '+str(error),file=sys.stderr)
        return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
