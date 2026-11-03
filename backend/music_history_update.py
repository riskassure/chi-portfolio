"""Prepare and publish aggregate listening-history rankings with conflict checks.

Preparation reads a Spotify ZIP, imported private history, and a catalog snapshot.
Application updates only derived music tables and retains a full database backup.
Raw listening records are never included in the publication payload.

Run with ``prepare --database SNAPSHOT --history HISTORY --archive ZIP --output JSON``
or ``apply --database TARGET --payload JSON --backups DIRECTORY``. Preparation
writes a new JSON file; apply mutates the target only after checking reviewed state.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from services.music.spotify_history import rank_history, six_months_before

TABLES = ('music_catalog', 'music_overrides', 'music_publication', 'music_publication_meta')


def fingerprint(db):
    """Include editorial inputs as well as the derived view in conflict detection."""
    content = {}
    for table in TABLES:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        rows = db.execute(f'SELECT * FROM {table}').fetchall() if exists else []
        content[table] = sorted([list(row) for row in rows], key=lambda row: json.dumps(row, sort_keys=True))
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def prepare(catalog, history, archive, as_of, scope='catalog'):
    """Rank exact Spotify IDs; catalog mode retains zero-play catalog songs."""
    if scope not in ('all_listened', 'catalog'):
        raise ValueError('Choose all_listened or catalog.')
    scores = rank_history(history, as_of)
    with closing(sqlite3.connect(Path(catalog).resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        expected = fingerprint(db)
        originals = {r['track_id']: dict(r) for r in db.execute('SELECT * FROM music_catalog')}
    with closing(sqlite3.connect(Path(history).resolve().as_uri()+'?mode=ro', uri=True)) as db:
        latest = db.execute('SELECT MAX(ended_at) FROM spotify_history').fetchone()[0]
    selected = {r['track_id'] for r in scores} if scope == 'all_listened' else set(originals)
    metadata = {}
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if not re.fullmatch(r'Streaming_History_(Audio|Video)_.+\.json', Path(info.filename).name):
                continue
            if info.file_size > 100 * 1024 * 1024:
                raise ValueError('History file exceeds the import limit.')
            with z.open(info) as stream:
                for record in json.load(stream):
                    uri = record.get('spotify_track_uri') or ''
                    track_id = uri.removeprefix('spotify:track:')
                    if track_id in selected:
                        metadata[track_id] = {
                            'track_name': record.get('master_metadata_track_name'),
                            'performer': record.get('master_metadata_album_artist_name'),
                            'album_name': record.get('master_metadata_album_album_name'),
                        }
    by_id = {r['track_id']: r for r in scores}
    ordered = sorted(selected, key=lambda tid: (-by_id.get(tid, {}).get('plays', 0),
                                              -by_id.get(tid, {}).get('ms_played', 0), tid))
    rows = []
    for rank, tid in enumerate(ordered, 1):
        row = dict(track_id=tid, genre=None, composition_name=None, unit_name=None,
                   composer=None, release_date=None, duration_string=None, popularity=None)
        row.update(metadata.get(tid, {}))
        row.update({k: v for k, v in originals.get(tid, {}).items() if k not in ('id', 'track_order') and v is not None})
        if not row.get('track_name'):
            raise ValueError('A ranked song is missing its title.')
        row['playlists'] = [row['spotify_playlist']] if row.get('spotify_playlist') else []
        row.update(rank=rank, plays=by_id.get(tid, {}).get('plays', 0))
        row.setdefault('spotify_playlist', '')
        rows.append(row)
    if not rows:
        raise ValueError('No qualifying songs; retain the previous ranking.')
    return dict(kind='music-history', expected=expected, rows=rows, meta=dict(
        source='history_export', catalog_scope=scope, target_count=len(rows),
        published_at=as_of.isoformat(), window_start=six_months_before(as_of).isoformat(),
        window_end=as_of.isoformat(), history_latest=latest, minimum_ms=30000,
        tracks_with_plays=sum(r['plays'] > 0 for r in rows),
        qualifying_plays=sum(r['plays'] for r in rows)))


def apply(database, payload, backups):
    """Apply a reviewed payload atomically; reject concurrent music edits.

Caller must stop affinity-ranking jobs before applying. The source catalog and
overrides remain authoritative and are never replaced by rows from a laptop.
"""
    if payload.get('kind') != 'music-history' or not payload.get('rows') or payload['meta'].get('source') != 'history_export':
        raise ValueError('Invalid listening-history publication.')
    rows, meta = payload['rows'], payload['meta']
    if len(rows) != meta['target_count'] or len({r['track_id'] for r in rows}) != len(rows):
        raise ValueError('Invalid ranking count or duplicate track IDs.')
    for i, row in enumerate(rows, 1):
        if row['rank'] != i or not re.fullmatch(r'[A-Za-z0-9]{22}', row['track_id']) or type(row['plays']) is not int or row['plays'] < 0:
            raise ValueError('Invalid ranked song.')
    database, backups = Path(database).resolve(), Path(backups).resolve()
    desired_rows = [(r['track_id'], r['rank'], json.dumps(r)) for r in rows]
    desired_meta = sorted((key, json.dumps(value)) for key, value in meta.items())
    with closing(sqlite3.connect(database.as_uri()+'?mode=rw', uri=True, timeout=30)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            current_rows = db.execute('SELECT * FROM music_publication ORDER BY rank').fetchall()
            current_meta = db.execute('SELECT * FROM music_publication_meta ORDER BY key').fetchall()
            if current_rows == desired_rows and current_meta == desired_meta:
                db.rollback()
                return {'status': 'ALREADY_PRESENT', 'tracks': len(rows)}
            if fingerprint(db) != payload['expected']:
                raise ValueError('Music changed since review; prepare against a fresh live snapshot.')
            backups.mkdir(parents=True, exist_ok=True)
            backup = backups / ('before-music-history-' + uuid.uuid4().hex + '.db')
            with backup.open('xb'):
                pass
            # A separate read connection can snapshot the committed state while
            # this connection holds the writer lock against concurrent updates.
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as source:
                with closing(sqlite3.connect(backup)) as target:
                    source.backup(target)
                    if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                        raise ValueError('Backup verification failed.')
            db.execute('DELETE FROM music_publication')
            db.executemany('INSERT INTO music_publication VALUES (?,?,?)', desired_rows)
            db.execute('DELETE FROM music_publication_meta')
            db.executemany('INSERT INTO music_publication_meta VALUES (?,?)', desired_meta)
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return {'status': 'APPLIED', 'tracks': len(rows), 'backup': str(backup),
            'history_latest': meta['history_latest'], 'published_at': meta['published_at']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('prepare')
    build.add_argument('--database', type=Path, required=True)
    build.add_argument('--history', type=Path, required=True)
    build.add_argument('--archive', type=Path, required=True)
    build.add_argument('--output', type=Path, required=True)
    build.add_argument('--scope', choices=['all_listened', 'catalog'], default='catalog')
    build.add_argument('--as-of', type=datetime.fromisoformat)
    publish = commands.add_parser('apply')
    publish.add_argument('--database', type=Path, required=True)
    publish.add_argument('--payload', type=Path, required=True)
    publish.add_argument('--backups', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'prepare':
        payload = prepare(args.database, args.history, args.archive,
                          args.as_of or datetime.now(timezone.utc), args.scope)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
        print(json.dumps(payload['meta'], indent=2))
    else:
        print(json.dumps(apply(args.database, json.loads(args.payload.read_text(encoding='utf-8')), args.backups), indent=2))


if __name__ == '__main__':
    main()
