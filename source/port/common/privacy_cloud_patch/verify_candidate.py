"""Verify the exact upstream result contract, without computing APK digests."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from apk_io import apk_info, compare_contract, signing_tool


def verify(original, candidate, record, verify_zip_crc=True):
    expected = json.loads(Path(record).read_text(encoding='utf-8'))
    entries = [e for e in expected['changed_entries'] if e.endswith('.dex')]
    contract = compare_contract(original, candidate, entries, expected['version_mode'] == 'max',
                                verify_zip_crc=verify_zip_crc)
    actual = apk_info(candidate)
    if actual['package'] != expected['original']['package']:
        raise ValueError('Candidate package mismatch')
    if actual['versionCode'] != expected['patched_manifest']['versionCode']:
        raise ValueError('Candidate version mismatch')
    original_block, ids = signing_tool().read_signing_block(Path(original).read_bytes())
    candidate_block, new_ids = signing_tool().read_signing_block(Path(candidate).read_bytes())
    if original_block != candidate_block or ids != new_ids:
        raise ValueError('Original signing block differs')
    with ZipFile(original) as src, ZipFile(candidate) as dst:
        if any(src.read(e) == dst.read(e) for e in entries):
            raise ValueError('A declared patched DEX was left unchanged')
    return {'status': 'static-contract-passed', 'candidate': str(candidate),
            'actual': actual, 'changed_entries': expected['changed_entries'],
            'contract': contract, 'original_signing_block_preserved': True,
            'runtime_verified': False, 'stock_signature_valid': False,
            'pipeline': 'unmodified upstream apk_patcher_open / record_entry / finalize',
            'digest_performed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify(args.original, args.candidate, args.record)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.exit(2, 'Verification failed: ' + str(exc) + '\n')
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': result['status'], 'versionCode': result['actual']['versionCode'],
                      'original_signing_block_preserved': True}, ensure_ascii=False))


if __name__ == '__main__':
    main()
