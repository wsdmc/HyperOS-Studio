"""Update metadata only from the exact Windows allocation sidecar."""
import json
import os
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
sidecar = json.loads((TASK / 'reports/runtime-windows-allocation.json').read_text())
path = TASK / 'runtime/manifest.json'
manifest = json.loads(path.read_text())
manifest['distribution_measurement'].update(
    files_without_manifest=sidecar['files'],
    logical_bytes_without_manifest=sidecar['logical_bytes'],
    allocated_bytes_without_manifest=sidecar['allocated_bytes'],
    allocation_measurement_method=sidecar['method'] + '; filesystem metadata overhead not included')
temporary = path.with_name(path.name + '.building')
temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
os.replace(temporary, path)
publication = TASK / 'reports/runtime-publication.json'
value = json.loads(publication.read_text())
value['distribution_measurement'] = manifest['distribution_measurement']
publication.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
print(json.dumps(manifest['distribution_measurement']))
