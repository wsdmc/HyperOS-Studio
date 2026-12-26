"""Future integration helper: false -> true only, preserving all other bytes.

Input is read-only. Output must be inside the explicitly provided work root.
No missing feature is inserted, no true/non-boolean value is rewritten.
"""
from pathlib import Path
import argparse,json,re,xml.etree.ElementTree as ET
FEATURE='support_power_mode'
def patch(data:bytes):
    root=ET.fromstring(data)
    entries=[e for e in root.findall('bool') if e.get('name')==FEATURE]
    if len(entries)!=1:return data,'unchanged: missing or duplicate bool'
    value=(entries[0].text or '').strip()
    if value!='false':return data,'unchanged: value is not false'
    # Exclude XML comments/CDATA from literal matching without shifting bytes.
    mask=re.sub(rb'<!--.*?-->|<!\[CDATA\[.*?\]\]>',lambda m:b' '*len(m[0]),data,flags=re.S)
    pattern=rb'<bool\b[^>]*\bname\s*=\s*([\x22\x27])support_power_mode\1[^>]*>\s*(false)\s*</bool\s*>'
    matches=list(re.finditer(pattern,mask))
    if len(matches)!=1:return data,'unchanged: nonstandard XML representation'
    start,end=matches[0].span(2)
    result=data[:start]+b'true'+data[end:]
    parsed=ET.fromstring(result)
    assert [e.text.strip() for e in parsed.findall('bool') if e.get('name')==FEATURE]==['true']
    return result,'changed: false -> true'
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--work-root',type=Path,required=True)
    args=p.parse_args();target=args.output.resolve();work=args.work_root.resolve()
    if not target.is_relative_to(work):p.error('output must be within work-root')
    if target==args.input.resolve():p.error('keep source read-only: input/output must differ')
    original=args.input.read_bytes();result,status=patch(original)
    target.parent.mkdir(parents=True,exist_ok=True)
    if not target.exists() or target.read_bytes()!=result:target.write_bytes(result)
    print(json.dumps({'feature':FEATURE,'status':status,'input':str(args.input),'output':str(target)},ensure_ascii=False))
if __name__=='__main__':main()
