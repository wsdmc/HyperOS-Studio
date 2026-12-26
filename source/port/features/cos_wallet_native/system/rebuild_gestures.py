"""Focused current-ROM rebuild after the owner-user runtime guard refinement."""
from pathlib import Path
import argparse,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import build as engine
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--port',type=Path,required=True);p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 engine.CARRIERS={k:v for k,v in engine.CARRIERS.items() if k in ('miui-services','SystemUI')}
 engine.build(a.port,a.project,a.output)
