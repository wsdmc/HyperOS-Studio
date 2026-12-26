"""Read-only offline backup structure and lock/vendor coverage; no Cargo or hashes."""
from pathlib import Path
import json
import os
import tomllib

stage = Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui/validation/complete-source-final10-20261117')
app = stage/'source/app'
config = tomllib.loads((app/'.cargo/config.toml').read_text('utf-8'))
vendor = stage/'offline-build/cargo-vendor'
lock = tomllib.loads((app/'Cargo.lock').read_text('utf-8'))
required = {(row['name'],row['version']) for row in lock['package'] if row.get('source','').startswith('registry+')}
registry = []
actual = set()
for directory in sorted(vendor.iterdir()):
    if not directory.is_dir() or not (directory/'Cargo.toml').is_file():
        continue
    manifest = tomllib.loads((directory/'Cargo.toml').read_text('utf-8'))['package']
    pair = (manifest['name'],manifest['version'])
    actual.add(pair)
    registry.append({'directory':directory.name,'name':pair[0],'version':pair[1],
                     'cargo_vendor_metadata_present':(directory/'.cargo-checksum.json').is_file()})
missing = sorted(required-actual)
extra = sorted(actual-required)
config_path = (app/config['source']['vendored-sources']['directory']).resolve()
toolchain_rows = []
for label in ('rust-toolchain','mingw64'):
    root = stage/'offline-build'/label
    files = []
    for directory,_,names in os.walk(root,followlinks=False):
        for name in names:
            path = Path(directory)/name
            metadata = path.lstat()
            files.append({'path':path.relative_to(stage).as_posix(),'bytes':metadata.st_size})
    toolchain_rows.append({'directory':label,'files':len(files),'logical_bytes':sum(row['bytes'] for row in files)})
report = {'scope':'Names, lengths, Cargo TOML name/version coverage and vendoring metadata presence only; no digests, compiler or Cargo execution',
          'vendor_crates':len(registry),'lock_registry_packages':len(required),'missing_registry_packages':missing,
          'extra_registry_packages':extra,'all_vendor_metadata_present':all(row['cargo_vendor_metadata_present'] for row in registry),
          'config_vendor_path':config['source']['vendored-sources']['directory'],
          'config_resolves_to_bundled_vendor':config_path == vendor.resolve(),
          'config_offline':config['net'].get('offline') is True,
          'patched_path_dependencies_preserved':all((app/'vendor'/name/'Cargo.toml').is_file() for name in ('egui_glass','tiny_http')),
          'toolchains':toolchain_rows,'registry':registry,'cargo_executed':False}
(stage/'offline-build/offline-structure-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({key:value for key,value in report.items() if key != 'registry'},ensure_ascii=False))
if missing or not report['all_vendor_metadata_present'] or not report['config_resolves_to_bundled_vendor'] or not report['config_offline']:
    raise SystemExit(1)
