"""Compare smali code by method and exception edges, allowing assembler catch coalescing."""
import re
from native_smali import METHOD,semantic_rows

def method_code(body):
    labels={};code=[];catches=[]
    for _,_,s in semantic_rows(body):
        if re.fullmatch(r':[\w.$-]+',s):labels[s]=len(code)
        elif s.startswith('.catch'):catches.append(s)
        elif s!='nop':code.append(s)
    def norm(s):
        parts=re.split(r'("(?:\\.|[^"\\])*")',s)
        for i in range(0,len(parts),2):
            parts[i]=re.sub(r'(?<![\w/;])(:[\w.$-]+)',lambda m:'@'+str(labels[m[1]]) if m[1] in labels else m[1],parts[i])
            parts[i]=parts[i].replace('const-string/jumbo ','const-string ')
            parts[i]=re.sub(r'^goto/(?:16|32) ','goto ',parts[i]);parts[i]=re.sub(r'\s+',' ',parts[i])
        return ''.join(parts)
    normalized=[norm(s) for s in code];handlers={}
    for c in catches:
        m=re.fullmatch(r'\.catch(all)?(?: (L[^;]+;))? \{(:[^ ]+) \.\. (:[^ ]+)\} (:[^ ]+)',c)
        if not m:raise RuntimeError('Unsupported catch '+c)
        start,end=labels[m[3]],labels[m[4]];target=labels[m[5]];kind=m[2] or 'all'
        for i in range(start,end):
            # DEX assembler can merge adjacent catches over operations that cannot throw.
            # Compare every instruction that can transfer to an exception handler.
            opcode=code[i].split()[0]
            if opcode.startswith(('invoke-','iget','iput','sget','sput','aget','aput','new-','filled-new-array','fill-array-data','check-cast','array-length','monitor-','throw','div-','rem-','const-class','instance-of')):
                item=(kind,target)
                if item not in handlers.setdefault(i,[]):handlers[i].append(item)
    return normalized,handlers

def class_code(text):
    return {m.group().splitlines()[0].split()[-1]:method_code(m.group()) for m in METHOD.finditer(text)}
