"""Validate real upstream finalizer output without signing or digest checks."""
from pathlib import Path
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parents[2]


def run(argv, log):
    with log.open('w', encoding='utf-8') as out:
        subprocess.run(list(map(str, argv)), check=True, stdout=out, stderr=subprocess.STDOUT)


def validate(work, port, kind):
    session = work/'session'
    original = session/'original.archive'
    candidate = Path((session/'archive.path').read_text(encoding='utf-8').strip())
    selected = (session/'changed.entries').read_text(encoding='utf-8').splitlines()
    with zipfile.ZipFile(original) as before, zipfile.ZipFile(candidate) as after:
        assert set(before.namelist()) == set(after.namelist())
        actual = [name for name in before.namelist() if before.read(name) != after.read(name)]
        assert set(actual) == set(selected), (actual, selected)
        result = {'kind':kind, 'actual_changed_entries':actual, 'selected_entries':selected,
                  'all_unselected_entries_preserved':True, 'original_archive_regular_file':not original.is_symlink(),
                  'new_signature':False}
        if kind == 'securitycenter':
            spec = importlib.util.spec_from_file_location('signing_block', port/'tools/apk_signing_block.py')
            module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            old_block, old_ids = module.read_signing_block(original.read_bytes())
            new_block, new_ids = module.read_signing_block(candidate.read_bytes())
            assert old_block == new_block and old_ids == new_ids
            result.update(original_signing_block_preserved=True, signing_block_bytes=len(old_block),
                          original_resources_arsc_preserved=before.read('resources.arsc') == after.read('resources.arsc'))
    (work/'archive-validation.json').write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=Path,required=True)
    parser.add_argument('--work',type=Path,required=True)
    parser.add_argument('--kind',choices=['securitycenter','miui-services'],required=True)
    parser.add_argument('--source',type=Path)
    args=parser.parse_args()
    work=args.work
    if args.source:
        work.mkdir(parents=True)
        candidate=work/args.source.name;shutil.copyfile(args.source,candidate)
        session=work/'session';session.mkdir()
        run(['bash','-c','set -euo pipefail\nsource "$1/tools/apk_patcher.sh"\napk_patcher_open "$2" "$3" jar',
             'validate-open',args.port,session,candidate],work/'decode.log')
        run([sys.executable,'-B',HERE/'patches/patch_decoded.py','--kind',args.kind,'--decoded',session/'decoded',
             '--session',session,'--record',work/'patch.json'],work/'patch.log')
        run(['bash',args.port/'tools/apk_patcher.sh','finalize',session],work/'finalize.log')
    validate(work,args.port,args.kind)


if __name__=='__main__':main()
