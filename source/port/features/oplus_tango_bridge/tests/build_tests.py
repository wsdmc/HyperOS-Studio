from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "native"))
from build import compile_helper
import argparse
parser=argparse.ArgumentParser()
parser.add_argument("--ndk",type=Path)
args=parser.parse_args()
compile_helper(ROOT / "out" / "tango-test-driver", [ROOT / "tests/test_driver.cpp"], ["TANGO_TEST_DRIVER"], ndk=args.ndk)
