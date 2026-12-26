"""Development-only independent overlay feature probe."""
from pathlib import Path
import os
import subprocess

root = Path('/root/op13-rust-guest-test/overlay-probe')
for relative in ('input/a', 'input/b', 'lower/a', 'lower/b', 'upper', 'owork', 'merged'):
    (root / relative).mkdir(parents=True, exist_ok=True)
(root / 'input/a/file').write_text('sample')
subprocess.run(['mount', '--bind', str(root / 'input/a'), str(root / 'lower/a')], check=True)
subprocess.run(['mount', '--bind', str(root / 'input/b'), str(root / 'lower/b')], check=True)
try:
    options = f'lowerdir={root}/lower,upperdir={root}/upper,workdir={root}/owork,metacopy=on,index=off,redirect_dir=on,xino=on'
    result = subprocess.run(['mount', '-t', 'overlay', 'overlay', '-o', options, str(root / 'merged')], capture_output=True, text=True)
    print({'mount': result.returncode, 'stderr': result.stderr})
    if result.returncode == 0:
        present = (root / 'merged/a/file').exists()
        print({'visible_bind_submount': present})
        if present:
            os.chmod(root / 'merged/a/file', 0o640)
            info = (root / 'upper/a/file').stat()
            print({'upper_bytes': info.st_size, 'upper_blocks': info.st_blocks,
                   'metacopy': os.getxattr(root / 'upper/a/file', 'trusted.overlay.metacopy').hex()})
        subprocess.run(['umount', str(root / 'merged')], check=True)
finally:
    for part in ('a', 'b'):
        subprocess.run(['umount', str(root / 'lower' / part)], check=True)
