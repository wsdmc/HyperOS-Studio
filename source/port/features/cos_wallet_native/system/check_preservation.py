"""Compare unrelated current-ROM methods to generated candidates without digests."""
from pathlib import Path
import sys,json
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT))
from patch import METHOD,canonical_code,descriptor
first=Path(sys.argv[1]);manifest=json.loads((first/'manifest.json').read_text());result=[]
for item in manifest['inputs']:
 source=ROOT/'build'/item['name']/'session/decoded';candidate=first/item['name']/'session/decoded'
 index={p.relative_to(candidate/p.relative_to(candidate).parts[0]).as_posix():p for p in candidate.glob('smali*/**/*.smali')}
 affected={(a['class'],a['method']) for a in item['anchors']};same=0;modified=0
 for p in source.glob('smali*/**/*.smali'):
  rel=p.relative_to(source/p.relative_to(source).parts[0]);matches=[index[rel.as_posix()]] if rel.as_posix() in index else []
  if len(matches)!=1:raise RuntimeError('Original class removed/duplicated '+str(rel))
  old=p.read_text();new=matches[0].read_text();owner=descriptor(old)
  newmethods={m.group().splitlines()[0]:canonical_code(m.group()) for m in METHOD.finditer(new)}
  for m in METHOD.finditer(old):
   signature=m.group().splitlines()[0];before=canonical_code(m.group());after=newmethods.pop(signature,None)
   if before!=after:
    if (owner,signature) not in affected:raise RuntimeError('Unrelated method changed '+owner+' '+signature)
    modified+=1
   else:same+=1
  if newmethods:raise RuntimeError('Unexpected method injected in existing class '+owner)
 result.append({'carrier':item['name'],'unrelated_methods_equal':same,'target_methods_changed':modified})
 print(result[-1],flush=True)
(first/'preservation.json').write_text(json.dumps(result,indent=2))
