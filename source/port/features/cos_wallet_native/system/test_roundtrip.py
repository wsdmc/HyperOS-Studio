"""Real DEX roundtrip/idempotence and unrelated-method preservation tests."""
from pathlib import Path
import argparse,importlib.util,json,os,shutil,subprocess,sys,zipfile,time
ROOT=Path(__file__).resolve().parent

def validate(port,first,out):
 port=Path(port).resolve();first=Path(first).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
 sys.path.insert(0,str(ROOT));sys.path.insert(0,str(port/'tools'))
 os.environ.update(COS_WALLET_PORT=str(port),JAVA_TOOL_OPTIONS='-Xmx1800m -XX:ActiveProcessorCount=3',PYTHONDONTWRITEBYTECODE='1')
 from patch import patch,descriptor,semantic_class,choose
 from native_smali import METHOD,canonical_code
 manifest=json.loads((first/'manifest.json').read_text());results=[]
 for item in manifest['inputs']:
  name=item['name']
  selected=os.environ.get('COS_WALLET_TEST_CARRIERS','').split(',')
  if selected!=[''] and name not in selected:continue
  root=out/name;root.mkdir(exist_ok=True);session=root/'session';session.mkdir(exist_ok=True);candidate=root/Path(item['candidate']).name;shutil.copyfile(item['candidate'],candidate)
  with (root/'decode.log').open('w') as log:
   subprocess.run(['bash','-c','set -euo pipefail; source "$1/tools/apk_patcher.sh"; apk_patcher_open "$2" "$3" "$4"','roundtrip',str(port),str(session),str(candidate),'jar' if candidate.suffix=='.jar' else 'apk'],cwd=port,check=True,stdout=log,stderr=subprocess.STDOUT)
  (session/'changed.entries').write_text('')
  changed={(a['class'],a['method']) for a in item['anchors']}
  before=first/name/'session/decoded';after=session/'decoded'
  # Source here is still the first patched smali; compare all original/owned class instruction streams through real assembly.
  index={}
  for current in after.glob('smali*/**/*.smali'):
   relative=current.relative_to(after/current.relative_to(after).parts[0]).as_posix()
   if relative in index:raise AssertionError('Duplicate class '+relative)
   index[relative]=current
  count=0
  for old in before.glob('smali*/**/*.smali'):
   rel=old.relative_to(before/old.relative_to(before).parts[0]);found=[index[rel.as_posix()]] if rel.as_posix() in index else []
   if len(found)!=1:raise AssertionError('Roundtrip class missing/duplicated '+str(rel))
   if semantic_class(old.read_text())!=semantic_class(found[0].read_text()):raise AssertionError('Roundtrip instructions changed '+str(rel))
   count+=1
  result=patch(name,session,first/('helpers-'+name)/'decoded',root/'repatch')
  if (session/'changed.entries').read_text().strip():raise AssertionError(name+' second patch modified actual DEX-roundtrip output')
  if any(a['changed'] for a in result):raise AssertionError(name+' was not idempotent')
  # APK/JAR stream exactly unchanged when second patch does no work.
  with zipfile.ZipFile(candidate) as a,zipfile.ZipFile(item['candidate']) as b:
   assert a.namelist()==b.namelist()
   assert all(a.read(n)==b.read(n) for n in a.namelist())
  results.append({'carrier':name,'roundtrip_classes':count,'idempotent':True,'all_zip_member_bytes_equal':True})
  print(name,'roundtrip+idempotence OK',count,flush=True)
 (out/'results.json').write_text(json.dumps(results,indent=2));return results
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--port',required=True);p.add_argument('--first',required=True);p.add_argument('--output',required=True);a=p.parse_args();validate(a.port,a.first,a.output)
