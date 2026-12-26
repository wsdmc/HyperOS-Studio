"""Record the concrete installed files and properties; no device identity gate."""
from pathlib import Path
import argparse,json,re
def main():
 p=argparse.ArgumentParser();p.add_argument('--project',type=Path,required=True);p.add_argument('--record',type=Path,required=True);a=p.parse_args();here=Path(__file__).resolve().parent
 files=[]
 for line in (a.record/'payload.tsv').read_text().splitlines():
  source,rel,mode,context=line.split('\t');f=a.project/rel
  if f.read_bytes()!=Path(source).read_bytes():raise SystemExit('Installed payload differs: '+rel)
  files.append(rel)
 props={}
 for part,wanted in json.loads((here/'config/properties.json').read_text()).items():
  f=a.project/part/'build.prop'
  if not f.is_file():f=a.project/part/'etc/build.prop'
  props[part]={}
  for key,value in wanted.items():
   found=re.findall(r'^'+re.escape(key)+r'=(.*)$',f.read_text(),re.M) if f.is_file() else []
   if f.is_file() and found!=[value]:raise SystemExit('Property mismatch: '+key)
   props[part][key]={'expected':value,'actual':found,'status':'preserved' if found else 'missing file; prop step skipped'}
 (a.record/'installed.json').write_text(json.dumps({'files':files,'properties':props,'policy_compiled':False,'device_tested':False,'runtime':'native init; no module mount or KSU bootstrap'},indent=2))
 print('Native files and full module property manifest recorded')
if __name__=='__main__':main()
