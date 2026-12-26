from pathlib import Path
import sys
port, session, report = map(Path, sys.argv[1:])
sys.path.insert(0, str(port / 'tools'))
from native_smali import widen_strings
widen_strings(session, report / 'jumbo')
