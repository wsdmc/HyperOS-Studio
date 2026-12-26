"""Configure bundled APK tools after extracting or moving the automation."""
from pathlib import Path
import argparse
import os

PORT=Path(__file__).resolve().parents[2]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ndk',type=Path,help='Optional Android NDK for native bridge modules')
    args=p.parse_args()
    tools=PORT/'host_tools'
    os.chmod(tools/'sdk-build-tools/zipalign',0o755)
    lines=['apktool='+str(tools/'apktool_3.0.3.jar'),'zipalign='+str(tools/'sdk-build-tools/zipalign')]
    if args.ndk:lines.append('ndk='+str(args.ndk.resolve()))
    (PORT/'local.properties').write_text('\n'.join(lines)+'\n')
    print('Host APK tool paths configured for '+str(PORT))
if __name__=='__main__':main()
