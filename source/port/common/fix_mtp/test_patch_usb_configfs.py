#!/usr/bin/env python3
"""Behavior and rejection tests; all temporary writes remain in this directory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from itertools import product

import patch_usb_configfs as patch

HERE=Path(__file__).resolve().parent
PHONE_INPUTS=Path(os.environ.get('USB_PHONE_INPUTS',str(HERE.parent/'phone-inputs')))
GADGET='/config/usb_gadget/example'
CONFIG=GADGET+'/configs/c.7'

def fixtures():
    system='# unrelated carrier comment\n'
    vendor='on zygote-start && property:vendor.usb.use_ffs_mtp=1\n'
    for function in ('mtp','ptp'):
        vendor+=f'    mkdir {GADGET}/functions/ffs.{function} 0770 system usb\n'
        vendor+=f'    mount functionfs {function} /dev/usb-ffs/{function} rmode=0770\n'
    vendor+='\n'
    for mode in patch.MODES:
        if ',adb' in mode:
            system+=f'on property:sys.usb.config={mode} && property:sys.usb.configfs=1\n    start adbd\n\n'
        header='on '+('property:sys.usb.ffs.ready=1 && ' if ',adb' in mode else '')
        system+=header+f'property:sys.usb.config={mode} && property:sys.usb.configfs=1\n'
        system+=f'    write {CONFIG}/strings/0x409/configuration "{mode.replace(",","_")}"\n'
        system+=f'    symlink {GADGET}/functions/{mode.split(",")[0]}.gs9 {CONFIG}/f1\n'
        if ',adb' in mode:system+=f'    symlink {GADGET}/functions/ffs.adb {CONFIG}/f2\n'
        system+=f'    write {GADGET}/UDC ${{sys.usb.controller}}\n    setprop sys.usb.state ${{sys.usb.config}}\n\n'
        vendor+=f'on property:sys.usb.config={mode} && property:vendor.usb.use_ffs_mtp=1 && property:sys.usb.configfs=1\n'
        vendor+=f'    symlink {GADGET}/functions/ffs.{mode.split(",")[0]} {CONFIG}/f1\n'
        if ',adb' in mode:vendor+=f'    symlink {GADGET}/functions/ffs.adb {CONFIG}/f2\n'
        vendor+=f'    symlink {CONFIG} {GADGET}/os_desc/c.7\n\n'
    restore='on property:sys.usb.config=adb && property:sys.usb.configfs=2\n    start adbd\n\n'
    restore+='on property:sys.usb.config=* && property:sys.usb.configfs=2\n    write /dev/kmsg "setusbconfig to"${sys.usb.config}\n\n'
    restore+='on property:sys.usb.config=rndis,adb && property:sys.usb.configfs=1\n    start adbd\n'
    return system,vendor,system+restore

def ramdump_fixtures(*, split=False):
    """The donor's strict normal/diagnostic layout with relocated gadget paths."""
    system,vendor,_=fixtures()
    if split:
        system,_=patch.transform(system,vendor)
    edits=[]
    originals={a.props['sys.usb.config']:a for a in patch.parse(fixtures()[0]) if patch.binder(a)}
    for action in patch.parse(system):
        if action.props.get('sys.usb.config') in ('mtp','mtp,adb') and patch.binder(action):
            end=action.raw.find('\n')+1
            content=action.header+' && property:ro.boot.ramdump=disable\n'+action.raw[end:]
            edits.append((action.start,action.end,content))
    for first,last,content in sorted(edits,reverse=True):system=system[:first]+content+system[last:]
    for mode,selector in product(('mtp','mtp,adb'),('0','1')):
        header='on '+('property:sys.usb.ffs.ready=1 && ' if ',adb' in mode else '')
        header+=f'property:sys.usb.config={mode} && property:sys.usb.configfs=1'
        header+=f' && property:ro.boot.ramdump=enable && property:vendor.usb.use_ffs_mtp={selector}\n'
        commands=[('write',CONFIG+'/strings/0x409/configuration','mtp_msc_adb' if ',adb' in mode else 'mtp_msc')]
        commands.extend(('rm',CONFIG+'/f'+str(index)) for index in range(1,6))
        commands.extend([
            ('write',GADGET+'/idVendor','0x2717'),
            ('write',GADGET+'/idProduct','0xff68' if ',adb' in mode else '0xff60'),
            ('write',GADGET+'/functions/mass_storage.0/lun.0/file','/dev/block/bootdevice/by-name/ramdump'),
            ('symlink',originals[mode].commands[1][1][1] if selector=='0' else GADGET+'/functions/ffs.mtp',CONFIG+'/f1'),
            ('symlink',GADGET+'/functions/mass_storage.0',CONFIG+'/f2'),
        ])
        if ',adb' in mode:commands.append(('symlink',GADGET+'/functions/ffs.adb',CONFIG+'/f3'))
        commands.extend([('write',GADGET+'/UDC','${sys.usb.controller}'),
                         ('setprop','sys.usb.state','${sys.usb.config}')])
        system+='\n'+header+''.join('    '+' '.join(words)+'\n' for words in commands)
    return system,vendor

def matches(action, values, event=None):
    return action.events==(() if event is None else (event,)) and all(
        (key in values and (value=='*' or values[key]==value)) for key,value in action.props.items())

def simulate(system, vendor, boot_value, mode, switch, ready):
    """Evaluate init conditions and execute selected USB commands in import order.

    This models the early-init default and later mode/ready property triggers;
    function mounts, kernel UDC binding and host enumeration require the phone.
    """
    values={'sys.usb.config':mode,'sys.usb.configfs':'1','vendor.usb.use_ffs_mtp':switch,
            'sys.usb.ffs.ready':ready,'sys.usb.controller':'test.dwc3','sys.usb.state':'none'}
    if boot_value is not None:values[patch.RAMDUMP_BOOT]=boot_value
    actions=patch.parse(system)
    for action in actions:
        if matches(action,values,'early-init'):
            for _,words in action.commands:
                if words==('setprop',patch.RAMDUMP_SELECTOR,patch.RAMDUMP_DEFAULT):
                    values[patch.RAMDUMP_SELECTOR]=values.get(patch.RAMDUMP_BOOT) or 'disable'
    executed=[];bindings=[];files={};links={}
    for action in patch.parse(vendor)+actions:
        if not matches(action,values):continue
        executed.append(action)
        if action.props.get('sys.usb.config')==mode and any(
                w[0]=='write' and w[1].endswith('/UDC') for _,w in action.commands if len(w)>1):
            bindings.append(action)
        for _,words in action.commands:
            command=words[0]
            if command=='rm':links.pop(words[1],None)
            if command=='symlink':links[words[2]]=words[1]
            if command=='write':files[words[1]]=values.get(words[2][2:-1],words[2]) if words[2].startswith('${') else words[2]
            if command=='setprop':values[words[1]]=values.get(words[2][2:-1],words[2]) if words[2].startswith('${') else words[2]
    return {'values':values,'bindings':bindings,'files':files,'links':links,'executed':executed}

def verify_matrix(test, source, vendor, normalized, *, gadget=GADGET, config=CONFIG):
    rows=[]
    initializer=patch.parse(normalized)[0]
    baseline=normalized[initializer.end:].replace('property:'+patch.RAMDUMP_SELECTOR+'=', 'property:ro.boot.ramdump=')
    # None additionally covers the genuinely absent property, alongside empty.
    for boot,mode,switch,ready in product((None,'','disable','enable','unknown'),patch.MODES,('0','1'),('0','1')):
        before=simulate(source,vendor,boot,mode,switch,ready)
        reference=simulate(baseline,vendor,boot,mode,switch,ready)
        result=simulate(normalized,vendor,boot,mode,switch,ready)
        allowed=(',adb' not in mode or ready=='1') and (mode.startswith('ptp') or boot!='unknown')
        test.assertEqual(len(result['bindings']),int(allowed),(boot,mode,switch,ready))
        test.assertEqual(result['values']['sys.usb.state'],mode if allowed else 'none')
        test.assertEqual(result['files'].get(gadget+'/UDC'),'test.dwc3' if allowed else None)
        if allowed:
            diagnostic=mode.startswith('mtp') and boot=='enable'
            binding=result['bindings'][0]
            test.assertEqual(binding.props.get(patch.RAMDUMP_SELECTOR),'enable' if diagnostic else 'disable' if mode.startswith('mtp') else None)
            label='mtp_msc'+('_adb' if ',adb' in mode else '') if diagnostic else mode.replace(',','_')
            test.assertEqual(result['files'][config+'/strings/0x409/configuration'],label)
            function=mode.split(',')[0]
            legacy=[w[1] for a in patch.parse(source) if a.props.get('sys.usb.config')==mode
                    for _,w in a.commands if len(w)==3 and w[0]=='symlink' and
                    w[2]==config+'/f1' and '.gs' in w[1]]
            test.assertTrue(legacy)
            test.assertEqual(result['links'][config+'/f1'],gadget+'/functions/ffs.'+function if switch=='1' else legacy[0])
            if diagnostic:
                test.assertEqual(result['links'][config+'/f2'],gadget+'/functions/mass_storage.0')
                test.assertEqual(result['files'][gadget+'/idVendor'],'0x2717')
                test.assertEqual(result['files'][gadget+'/functions/mass_storage.0/lun.0/file'],'/dev/block/bootdevice/by-name/ramdump')
                if ',adb' in mode:test.assertEqual(result['links'][config+'/f3'],gadget+'/functions/ffs.adb')
            elif ',adb' in mode:test.assertEqual(result['links'][config+'/f2'],gadget+'/functions/ffs.adb')
        if mode.startswith('ptp') or boot in ('disable','enable','unknown'):
            test.assertEqual(result['files'],reference['files'])
            test.assertEqual(result['links'],reference['links'])
            test.assertEqual(result['values']['sys.usb.state'],reference['values']['sys.usb.state'])
        starts=[a for a in result['executed'] if [w for _,w in a.commands]==[('start','adbd')]]
        test.assertEqual(len(starts),int(',adb' in mode))
        rows.append({'boot_ramdump':boot,'mode':mode,'use_ffs_mtp':switch,'adb_ready':ready,
                     'before_binding_count':len(before['bindings']),'binding_count':len(result['bindings']),
                     'state':result['values']['sys.usb.state']})
    return rows

class TransformTests(unittest.TestCase):
    def setUp(self):self.system,self.vendor,self.base=fixtures()

    def test_original_and_unrelated_text(self):
        original=self.system+'# preserved footer\non boot\n    setprop example.keep 1\n'
        updated,report=patch.transform(original,self.vendor,self.base)
        self.assertEqual([m['state'] for m in report['modes']],['split']*4)
        self.assertEqual(len(report['restored_actions']),3)
        self.assertIn('# preserved footer\non boot\n    setprop example.keep 1\n',updated)
        self.assertTrue(updated.startswith('# unrelated carrier comment\n'))

    def test_only_matching_branch_and_ready_order(self):
        updated,_=patch.transform(self.system,self.vendor)
        actions=patch.parse(updated)
        for mode in patch.MODES:
            bindings=[a for a in actions if a.props.get('sys.usb.config')==mode and patch.binder(a)]
            self.assertEqual(len(bindings),2)
            for action in bindings:
                words=[w for _,w in action.commands]
                self.assertEqual(words[-2:], [('write',GADGET+'/UDC','${sys.usb.controller}'),
                                             ('setprop','sys.usb.state','${sys.usb.config}')])
                self.assertEqual(action.props.get('sys.usb.ffs.ready'), '1' if ',adb' in mode else None)
                self.assertEqual(sum(w[0]=='symlink' for w in words),
                                 (2 if ',adb' in mode else 1) if action.props['vendor.usb.use_ffs_mtp']=='0' else 0)
            for switch in ('0','1'):
                self.assertEqual(sum(a.props['vendor.usb.use_ffs_mtp']==switch for a in bindings),1)
        # ADB startup remains independent of the switch and ready property.
        for mode in ('mtp,adb','ptp,adb'):
            starts=[a for a in actions if a.props.get('sys.usb.config')==mode and [w for _,w in a.commands]==[('start','adbd')]]
            self.assertEqual(starts[0].props,{'sys.usb.config':mode,'sys.usb.configfs':'1'})

    def test_half_repaired_modes(self):
        fully,_=patch.transform(self.system,self.vendor)
        original={a.props['sys.usb.config']:a for a in patch.parse(self.system) if patch.binder(a)}
        half=fully
        for action in sorted(patch.parse(fully),key=lambda a:a.start,reverse=True):
            mode=action.props.get('sys.usb.config')
            if mode in ('ptp','ptp,adb') and patch.binder(action):
                replacement=original[mode].raw if action.props['vendor.usb.use_ffs_mtp']=='0' else ''
                half=half[:action.start]+replacement+half[action.end:]
        updated,report=patch.transform(half,self.vendor)
        self.assertEqual([m['state'] for m in report['modes']],['already_split']*2+['split']*2)
        self.assertFalse(patch.transform(updated,self.vendor)[1]['changed'])

    def test_base_restore_and_full_idempotence(self):
        updated,_=patch.transform(self.system,self.vendor,self.base)
        again,report=patch.transform(updated,self.vendor,self.base)
        self.assertEqual(again,updated)
        self.assertFalse(report['changed'])
        self.assertEqual(report['restored_actions'],[])
        self.assertEqual(patch.transform(self.base,self.vendor,self.base)[1]['restored_actions'],[])

    def test_crlf_and_no_final_newline(self):
        source=self.system.replace('\n','\r\n').rstrip('\r\n')
        updated,_=patch.transform(source,self.vendor,self.base)
        self.assertNotIn('\n',updated.replace('\r\n',''))
        self.assertEqual(patch.transform(updated,self.vendor,self.base)[0],updated)

    def test_unknown_and_truncated_pair_rejected(self):
        for source in (self.system.replace('${sys.usb.controller}','other',1),
                       self.system.replace('property:sys.usb.config=mtp &&','property:sys.usb.config=mtp && property:extra=1 &&',1),
                       self.system+self.system,
                       self.system.replace('property:sys.usb.config=mtp &&','property:sys.usb.config=mtp && property:vendor.usb.use_ffs_mtp=0 &&',1)):
            with self.subTest(source=source[:80]),self.assertRaises(patch.Unsupported):patch.transform(source,self.vendor)
        with self.assertRaises(patch.Unsupported):patch.transform(self.system,self.vendor.replace('functions/ffs.ptp','functions/unknown'))

    def test_wildcard_and_extra_vendor_writer_rejected(self):
        extra='on property:sys.usb.config=*\n    write '+GADGET+'/UDC ${sys.usb.controller}\n'
        with self.assertRaises(patch.Unsupported):patch.transform(self.system+extra,self.vendor)
        extra='on property:sys.usb.config=mtp && property:sys.usb.configfs=1\n    symlink '+GADGET+'/functions/mtp.gs9 '+CONFIG+'/f1\n'
        with self.assertRaises(patch.Unsupported):patch.transform(self.system,self.vendor+extra)

    def test_conflicting_or_missing_base_action_rejected(self):
        for base in (self.system,self.base.replace('    start adbd\n','    stop adbd\n'),self.base+self.base):
            with self.assertRaises(patch.Unsupported):patch.transform(self.system,self.vendor,base)
        modified=self.system+'on property:sys.usb.config=adb && property:sys.usb.configfs=2 && property:extra=1\n    start adbd\n'
        with self.assertRaises(patch.Unsupported):patch.transform(modified,self.vendor,self.base)

class RamdumpTests(unittest.TestCase):
    def setUp(self):self.system,self.vendor=ramdump_fixtures(split=True)

    def test_complete_original_and_split_layout_behavior_matrix(self):
        for split in (False,True):
            with self.subTest(split=split):
                source,vendor=ramdump_fixtures(split=split)
                normalized,report=patch.transform(source,vendor)
                self.assertTrue(normalized.startswith('on early-init\n    setprop '+patch.RAMDUMP_SELECTOR+' '+patch.RAMDUMP_DEFAULT+'\n\n'))
                self.assertEqual(report['ramdump_selector']['state'],'normalized')
                self.assertEqual(report['ramdump_selector']['unknown'],'no_mtp_binding')
                self.assertEqual(len(verify_matrix(self,source,vendor,normalized)),80)
                repeated,again=patch.transform(normalized,vendor)
                self.assertEqual(repeated,normalized)
                self.assertFalse(again['changed'])
                self.assertEqual(again['ramdump_selector']['state'],'already_normalized')

    def test_no_ramdump_input_does_not_add_selector(self):
        source,vendor,_=fixtures()
        output,report=patch.transform(source,vendor)
        self.assertNotIn(patch.RAMDUMP_SELECTOR,output)
        self.assertEqual(report['ramdump_selector']['state'],'not_present')
        extra='on early-init\n    setprop '+patch.RAMDUMP_SELECTOR+' '+patch.RAMDUMP_DEFAULT+'\n\n'
        with self.assertRaises(patch.Unsupported):patch.transform(extra+source,vendor)

    def test_preserve_commands_and_unrelated_actions_exactly(self):
        normalized,_=patch.transform(self.system,self.vendor)
        expected='on early-init\n    setprop '+patch.RAMDUMP_SELECTOR+' '+patch.RAMDUMP_DEFAULT+'\n\n'
        expected+=self.system.replace('property:ro.boot.ramdump=','property:'+patch.RAMDUMP_SELECTOR+'=')
        self.assertEqual(normalized,expected)
        before=[a.raw for a in patch.parse(self.system) if 'ro.boot.ramdump' not in a.props]
        after=[a.raw for a in patch.parse(normalized) if patch.RAMDUMP_SELECTOR not in a.props and a.events!=('early-init',)]
        self.assertEqual(after,before)

    def test_relocated_paths_trigger_and_action_order_crlf(self):
        source=self.system.replace(GADGET,'/config/usb_gadget/reordered3').replace('/c.7','/b.23').replace('.gs9','.gs42')
        vendor=self.vendor.replace(GADGET,'/config/usb_gadget/reordered3').replace('/c.7','/b.23')
        actions=patch.parse(source)
        reordered=[]
        for action in reversed(actions):
            header='on '+' && '.join(reversed(action.header[3:].split(' && ')))
            reordered.append(header+'\n'+action.raw[action.raw.find('\n')+1:])
        source='\n'.join(reordered).replace('\n','\r\n').rstrip('\r\n')
        output,_=patch.transform(source,vendor)
        self.assertNotIn('\n',output.replace('\r\n',''))
        self.assertEqual(output,patch.transform(output,vendor)[0])
        self.assertEqual(len(verify_matrix(self,source,vendor,output,gadget='/config/usb_gadget/reordered3',config='/config/usb_gadget/reordered3/configs/b.23')),80)

    def test_incomplete_unknown_and_modified_diagnostic_rejected(self):
        actions=patch.parse(self.system)
        diagnostic=next(a for a in actions if a.props.get('ro.boot.ramdump')=='enable')
        normal=next(a for a in actions if a.props.get('ro.boot.ramdump')=='disable')
        variants=[self.system[:diagnostic.start]+self.system[diagnostic.end:],
                  self.system+diagnostic.raw,self.system+normal.raw,
                  self.system.replace('ro.boot.ramdump=disable','ro.boot.ramdump=unknown',1),
                  self.system.replace('ro.boot.ramdump=disable','extra.condition=disable',1),
                  self.system.replace('ro.boot.ramdump=enable','extra.condition=enable'),
                  self.system.replace('idVendor 0x2717','idVendor 0x1234',1),
                  self.system.replace('mass_storage.0/lun.0/file /dev/block/bootdevice/by-name/ramdump','mass_storage.0/lun.0/file other',1),
                  self.system.replace('ro.boot.ramdump=',patch.RAMDUMP_SELECTOR+'=',1)]
        for source in variants:
            with self.subTest(source=source[-100:]),self.assertRaises(patch.Unsupported):patch.transform(source,self.vendor)

    def test_initializer_missing_duplicate_unknown_late_and_half_migration_rejected(self):
        normalized,_=patch.transform(self.system,self.vendor)
        initializer=patch.parse(normalized)[0]
        variants=[normalized[initializer.end:],initializer.raw+normalized,
                  normalized.replace(patch.RAMDUMP_DEFAULT,'disable',1),
                  normalized.replace('on early-init','on boot',1),
                  '# before initializer\n'+normalized,
                  normalized[initializer.end:]+'\n'+initializer.raw,
                  normalized.replace('property:'+patch.RAMDUMP_SELECTOR+'=','property:ro.boot.ramdump=',1)]
        for source in variants:
            with self.subTest(source=source[:100]),self.assertRaises(patch.Unsupported):patch.transform(source,self.vendor)

    def test_extra_selector_references_writers_and_global_binding_rejected(self):
        normalized,_=patch.transform(self.system,self.vendor)
        extras=['on boot\n    setprop '+patch.RAMDUMP_SELECTOR+' enable\n',
                'on property:'+patch.RAMDUMP_SELECTOR+'=enable\n    setprop example 1\n',
                'on boot\n    write /dev/kmsg ${'+patch.RAMDUMP_SELECTOR+'}\n',
                'on boot\n    exec /system/bin/sh -c "echo # '+patch.RAMDUMP_SELECTOR+'"\n',
                'on property:other=1\n    write '+GADGET+'/UDC ${sys.usb.controller}\n',
                'on property:sys.usb.config=*\n    write '+GADGET+'/UDC ${sys.usb.controller}\n']
        for extra in extras:
            for source in (self.system,normalized):
                with self.subTest(extra=extra),self.assertRaises(patch.Unsupported):patch.transform(source+extra,self.vendor)
            with self.subTest(vendor=extra),self.assertRaises(patch.Unsupported):patch.transform(self.system,self.vendor+extra)
        comment='# '+patch.RAMDUMP_SELECTOR+' is documentary only\n'
        self.assertEqual(patch.transform(normalized+comment,self.vendor)[0],normalized+comment)

    @unittest.skipUnless(PHONE_INPUTS.is_dir(),'saved phone RC inputs not supplied')
    def test_real_phone_rc_full_matrix_and_exact_gate_diff(self):
        phone=PHONE_INPUTS
        source=(phone/'system-init-usb-configfs.rc').read_bytes().decode('utf-8')
        vendor=(phone/'vendor-init-qcom-usb.rc').read_bytes().decode('utf-8')
        output,report=patch.transform(source,vendor)
        newline='\r\n' if '\r\n' in source else '\n'
        expected='on early-init'+newline+'    setprop '+patch.RAMDUMP_SELECTOR+' '+patch.RAMDUMP_DEFAULT+newline+newline
        expected+=source.replace('property:ro.boot.ramdump=','property:'+patch.RAMDUMP_SELECTOR+'=')
        self.assertEqual(output,expected)
        self.assertEqual([m['state'] for m in report['modes']],['already_split']*4)
        self.assertEqual(len(verify_matrix(self,source,vendor,output,gadget='/config/usb_gadget/g1',config='/config/usb_gadget/g1/configs/b.1')),80)
        self.assertEqual(output,patch.transform(output,vendor)[0])

class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='.usb-test-',dir=HERE)
        self.addCleanup(self.temporary.cleanup)
        self.project=Path(self.temporary.name)/'project'
        self.system=self.project/'system/system/etc/init/hw/init.usb.configfs.rc'
        self.vendor=self.project/'vendor/etc/init/hw/init.vendor.usb.rc'
        system,vendor,_=fixtures()
        self.write(self.system,system);self.write(self.vendor,vendor)
        self.root=self.system.parent/'init.rc'
        self.importer=self.vendor.parent/'init.anychip.rc'
        self.write(self.root,'import /vendor/etc/init/hw/init.${ro.hardware}.rc\nimport /system/etc/init/hw/init.usb.configfs.rc\n')
        self.write(self.importer,'import /vendor/etc/init/hw/init.vendor.usb.rc\n')

    def write(self,path,text):path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf-8')

    def test_current_order_and_optional_missing(self):
        self.write(self.importer,self.importer.read_text()+'import /vendor/etc/init/hw/missing.rc\n')
        order=patch.validate_import_order(self.system,self.vendor)
        self.assertTrue(order['verified'])
        self.assertEqual(order['hardware_importer'],'anychip')
        self.assertEqual(len(order['missing_optional_imports']),1)

    def test_reverse_missing_duplicate_and_cycle_rejected(self):
        valid=self.root.read_text()
        variants=['\n'.join(reversed(valid.splitlines()))+'\n',
                  'import /system/etc/init/hw/init.usb.configfs.rc\n',
                  valid+'import /vendor/etc/init/hw/init.${ro.hardware}.rc\n',
                  valid+'import /system/etc/init/hw/init.rc\n']
        for content in variants:
            self.write(self.root,content)
            with self.assertRaises(patch.Unsupported):patch.validate_import_order(self.system,self.vendor)

    def test_later_conflicting_carrier_rejected(self):
        late=self.project/'system_ext/etc/init/late.rc'
        for text in ('on property:sys.usb.config=mtp && property:sys.usb.configfs=1\n    write '+GADGET+'/UDC ${sys.usb.controller}\n',
                     'on property:sys.usb.ffs.ready=1\n    rm '+CONFIG+'/f1\n'):
            self.write(late,text)
            with self.assertRaises(patch.Unsupported):patch.validate_import_order(self.system,self.vendor)

    def test_ramdump_selector_writers_and_references_in_import_closure_rejected(self):
        system,vendor=ramdump_fixtures(split=True)
        normalized,_=patch.transform(system,vendor)
        self.write(self.system,normalized);self.write(self.vendor,vendor)
        self.assertTrue(patch.validate_import_order(self.system,self.vendor)['verified'])
        late=self.project/'system_ext/etc/init/late.rc'
        for content in ('on early-init\n    setprop '+patch.RAMDUMP_SELECTOR+' enable\n',
                        'on boot\n    setprop '+patch.RAMDUMP_SELECTOR+' disable\n',
                        'on property:'+patch.RAMDUMP_SELECTOR+'=enable\n    setprop example 1\n',
                        'on boot\n    write /dev/kmsg ${'+patch.RAMDUMP_SELECTOR+'}\n'):
            self.write(late,content)
            with self.assertRaises(patch.Unsupported):patch.validate_import_order(self.system,self.vendor)
        late.unlink()
        for content in ('on early-init\n    setprop '+patch.RAMDUMP_SELECTOR+' disable\n',
                        'on property:'+patch.RAMDUMP_SELECTOR+'=enable\n    setprop example 1\n'):
            self.write(self.importer,'import /vendor/etc/init/hw/init.vendor.usb.rc\n'+content)
            with self.assertRaises(patch.Unsupported):patch.validate_import_order(self.system,self.vendor)

    def test_cli_rejection_does_not_write_output(self):
        self.write(self.root,'import /system/etc/init/hw/init.usb.configfs.rc\n')
        output=Path(self.temporary.name)/'candidate.rc'
        result=subprocess.run([sys.executable,str(HERE/'patch_usb_configfs.py'),'--system-rc',str(self.system),
                               '--vendor-rc',str(self.vendor),'--output',str(output)],capture_output=True,text=True,
                              env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        self.assertEqual(result.returncode,1);self.assertFalse(output.exists())
        self.assertNotIn('Traceback',result.stderr)

    def test_cli_in_place_mode_and_report(self):
        os.chmod(self.system,0o640)
        before_mode=self.system.stat().st_mode&0o777
        report=Path(self.temporary.name)/'report.json'
        result=subprocess.run([sys.executable,str(HERE/'patch_usb_configfs.py'),'--system-rc',str(self.system),
                               '--vendor-rc',str(self.vendor),'--in-place','--report',str(report)],capture_output=True,text=True,
                              env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(report.exists());self.assertEqual(self.system.stat().st_mode&0o777,before_mode)
        self.assertFalse(patch.transform(self.system.read_text(),self.vendor.read_text())[1]['changed'])

    def test_unknown_bootstrap_and_symlink_rejected(self):
        self.write(self.project/'vendor/build.prop','ro.boot.init_rc=/custom.rc\n')
        with self.assertRaises(patch.Unsupported):patch.validate_import_order(self.system,self.vendor)
        self.write(self.project/'vendor/build.prop','')
        target=self.importer.parent/'alias.rc';target.symlink_to(self.importer.name)
        self.write(self.root,'import /vendor/etc/init/hw/alias.rc\nimport /system/etc/init/hw/init.usb.configfs.rc\n')
        with self.assertRaises(patch.Unsupported):patch.validate_import_order(self.system,self.vendor)

class CurrentTreeTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('USB_CURRENT_SYSTEM'),'current source paths not supplied')
    def test_actual_current_original_and_candidate(self):
        system=Path(os.environ['USB_CURRENT_SYSTEM']);vendor=Path(os.environ['USB_CURRENT_VENDOR'])
        base=Path(os.environ['USB_CURRENT_BASE']) if os.environ.get('USB_CURRENT_BASE') else None
        order=patch.validate_import_order(system,vendor)
        current=system.read_text();vendor_text=vendor.read_text();base_text=base.read_text() if base else None
        updated,report=patch.transform(current,vendor_text,base_text,import_order=order)
        self.assertEqual([m['mode'] for m in report['modes']],list(patch.MODES))
        self.assertTrue(all(m['state'] in ('split','already_split') for m in report['modes']))
        self.assertTrue(report['import_order']['verified'])
        self.assertEqual(updated,patch.transform(updated,vendor_text,base_text)[0])
        if base_text is not None:
            original,original_report=patch.transform(base_text,vendor_text,base_text,import_order=order)
            self.assertEqual(original_report['restored_actions'],[])
            self.assertFalse(patch.transform(original,vendor_text,base_text)[1]['changed'])

if __name__=='__main__':unittest.main(verbosity=2)
