"""Publication is determined by an explicit build result, never file existence."""
import json
from pathlib import Path
import sys


def action(result):
    if result.get('publish_required') is False and result.get('patch', {}).get('state') == 'already_patched':
        return 'unchanged'
    if (result.get('publish_required') is True and result.get('patch', {}).get('state') == 'patched'
            and result.get('reopen', {}).get('state') == 'already_patched'):
        return 'publish'
    raise ValueError('Missing or inconsistent publication result')


if __name__ == '__main__':
    try:
        print(action(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))))
    except (OSError, ValueError, AttributeError) as error:
        print('Sidebar publication: ' + str(error), file=sys.stderr)
        sys.exit(1)
