#!/usr/bin/env python3
"""Generate a current-source-only runtime patch plan; never edits the ELF."""
import argparse,json
from pathlib import Path
from generate_contract import run_seam_contract

def plan(sensor):
    contract=run_seam_contract(sensor)
    return {'sensor_source':str(sensor),'disk_text_mutated':False,'runtime_seam':contract,
            'entry':'threadRunSeam BTI c; mov x4,x8; mov x5,x19; direct B fusionBeforeThreadRun',
            'calling_convention':'Original Thread*(x0), name(x1), priority(w2), stack(x3), actual run(x4), actual service(x5)',
            'range':'Both direct branch directions must fit signed AArch64 imm26; runtime ±128MiB checked',
            'transaction':'Preflight all hook words+window+branch ranges; prepare trampolines; commit entry hooks and seam; partial write restores all entries and seam; routing stays disabled on failure',
            'registration':'Alias restored before official onSensorFound/register; current handle1001/type5/exact Next Gen name verified before original Thread run; one-shot successful invocation only',
            'not_reusable':'No plan VA may be reused on another ELF. Generate after final loader DT_NEEDED/patchelf changes.',
            'runtime_verified':False}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--sensor',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    args.output.write_text(json.dumps(plan(args.sensor),indent=2)+'\n')
    print('Generated current SensorService runtime seam plan; disk ELF unchanged')
