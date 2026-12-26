"""Read-only effective allow checks for the audited self-mem hook mechanism."""
from pathlib import Path
import re

REQUIRED=[('system_server','proc','dir',{'search'}),('system_server','proc','lnk_file',{'read'}),
          ('system_server','system_server','dir',{'search'}),('system_server','system_server','file',{'read','write','open'}),
          ('system_server','system_lib_file','file',{'read','open','map','execute'})]

def verify(project):
 project=Path(project);system='system/system' if (project/'system/system').is_dir() else 'system'
 paths=[project/system/'etc/selinux/plat_sepolicy.cil',project/'vendor/etc/selinux/vendor_sepolicy.cil',project/'system_ext/etc/selinux/system_ext_sepolicy.cil',project/'product/etc/selinux/product_sepolicy.cil']
 attrs={};unsupported=set();types=set();allows=[]
 for path in paths:
  if not path.is_file():continue
  for n,line in enumerate(path.read_text().splitlines(),1):
   declaration=re.match(r'\((?:type|typeattribute)\s+(\S+)\)',line)
   if declaration:types.add(declaration[1])
   attribute=re.match(r'\(typeattributeset\s+(\S+)\s+\((.*)\)\)',line)
   if attribute:
    if '(' in attribute[2] or ')' in attribute[2]:unsupported.add(attribute[1])
    else:attrs.setdefault(attribute[1],set()).update(attribute[2].split())
   allow=re.match(r'\(allow\s+(\S+)\s+(\S+)\s+\((\S+)\s+\((.*)\)\)\)',line)
   if allow:allows.append((allow[1],allow[2],allow[3],set(re.findall(r'[^\s()]+',allow[4])),str(path),n))
 def expands(name,target):
  visited=set();todo=[name]
  while todo:
   item=todo.pop()
   if item==target:return True
   if item not in visited:
    visited.add(item)
    if item in unsupported:return False
    todo.extend(attrs.get(item,set()))
  return False
 checked=[];missing=[]
 for source,target,kind,permissions in REQUIRED:
  if source not in types or target not in types:raise ValueError('Missing real self-memory policy type: '+source+'/'+target)
  present=set();evidence=[]
  for a,b,c,p,path,line in allows:
   if c==kind and expands(a,source) and (expands(b,target) or b=='self' and source==target):present.update(p);evidence.append({'path':path,'line':line})
  absent=permissions-present
  checked.append({'source':source,'target':target,'class':kind,'required':sorted(permissions),'missing':sorted(absent),'evidence':evidence})
  if absent:missing.append((source,'self' if source==target else target,kind,' '.join(sorted(absent))))
 return {'status':'passed-required-effective-allows' if not missing else 'missing-audited-real-SID-permissions','checks':checked,'narrow_missing_rules':missing,
         'proc_pid_mem_used':False,'ptrace_rule_required':False,'runtime_verified':False,
         'limits':'Positive CIL attributes only. Kernel FOLL_FORCE and actual AVC behavior require device verification; no invented proc label or process ptrace grant.'}
