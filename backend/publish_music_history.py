"""Publish a reviewed history ranking through the existing hosting connections.

Run with --payload JSON --receipt NEW_JSON --apply after local review. Disables
only matching affinity-ranking scheduled tasks, retaining their configuration in
the receipt, then applies aggregate music rows over SSH with conflict checks and
a verified backup. Does not upload raw history or replace the live database.
"""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from pythonanywhere_api import HOST, SETTINGS, NoRedirects, validate

BOOTSTRAP = '''
import json, os, sys, types
from pathlib import Path
os.umask(0o077)
request = json.load(sys.stdin)
root = Path('/home') / request['username'] / 'chi-portfolio'
module = types.ModuleType('music_history_update')
module.__file__ = str(root / 'backend/music_history_update.py')
exec(compile(request['source'], module.__file__, 'exec'), module.__dict__)
result = module.apply(root / 'backend/portfolio.db', request['payload'], root.parent / 'backups')
print('MUSIC_RESULT=' + json.dumps(result))
'''


def publish(payload_path, receipt_path):
    """Keep the old schedule disabled on uncertain results; never retry blindly."""
    payload = json.loads(payload_path.read_text(encoding='utf-8'))
    if payload.get('kind') != 'music-history' or payload.get('meta', {}).get('catalog_scope') != 'catalog':
        raise ValueError('This publisher requires a reviewed existing-catalog history ranking.')
    settings = validate(json.loads(SETTINGS.read_text(encoding='utf-8')))
    username = settings['username']
    receipt = dict(status='PENDING', payload=str(payload_path.resolve()),
                   expected=payload['expected'], ranking=payload['meta'], disabled_tasks=[])
    with receipt_path.open('x', encoding='utf-8') as stream:
        json.dump(receipt, stream, indent=2)

    def record():
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding='utf-8')

    opener = build_opener(NoRedirects())
    headers = {'Authorization': 'Token ' + settings['token']}
    base = f'{HOST}/api/v0/user/{username}/schedule/'
    with opener.open(Request(base, headers=headers), timeout=30) as response:
        tasks = json.load(response)
    for task in tasks:
        command = task.get('command', '')
        if ('-m services.music.spotify_top ' not in command or
                f'/home/{username}/chi-portfolio/backend/portfolio.db' not in command):
            continue
        receipt['disabled_tasks'].append(task)
        record()
        url = base + str(int(task['id'])) + '/'
        if task['enabled']:
            request = Request(url, data=urlencode({'enabled': 'false'}).encode(), headers=headers, method='PATCH')
            with opener.open(request, timeout=30) as response:
                json.load(response)
        with opener.open(Request(url, headers=headers), timeout=30) as response:
            if json.load(response)['enabled']:
                raise RuntimeError('Affinity-ranking job is still enabled; publication stopped.')
    receipt['status'] = 'SCHEDULE_CHECKED'
    record()
    request = dict(username=username, payload=payload,
                   source=Path(__file__).with_name('music_history_update.py').read_text(encoding='utf-8'))
    command = 'python3.13 -I -B -c ' + shlex.quote(BOOTSTRAP)
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15',
                             username+'@ssh.pythonanywhere.com', command], input=json.dumps(request),
                            text=True, encoding='utf-8', stdout=subprocess.PIPE, check=True, timeout=90)
    lines = [line.removeprefix('MUSIC_RESULT=') for line in result.stdout.splitlines() if line.startswith('MUSIC_RESULT=')]
    if len(lines) != 1:
        raise RuntimeError('Publication result is uncertain; inspect live before retrying.')
    receipt.update(json.loads(lines[0]))
    record()
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    publish(args.payload, args.receipt)
