"""Verify export ranking, safe publication, and concurrent-edit protection."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_history_update import prepare, apply
from services.music.spotify_history import import_history


class HistoryUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db, self.history, self.zip = [self.root / n for n in ('catalog.db', 'history.db', 'export.zip')]
        self.now = datetime(2026, 11, 2, tzinfo=timezone.utc)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript('''CREATE TABLE music_catalog(track_id TEXT, track_name TEXT, composer TEXT, spotify_playlist TEXT);
                CREATE TABLE music_overrides(track_id TEXT, field TEXT, value TEXT);
                CREATE TABLE music_publication(track_id TEXT PRIMARY KEY, rank INTEGER, data TEXT);
                CREATE TABLE music_publication_meta(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE unrelated(value TEXT); INSERT INTO unrelated VALUES ('preserve');''')
            db.execute('INSERT INTO music_catalog VALUES (?,?,?,?)', ('a'*22, 'Edited title', 'Composer', 'Playlist'))
            db.execute('INSERT INTO music_catalog VALUES (?,?,?,?)', ('c'*22, 'No plays', '', 'Playlist'))
            db.execute('INSERT INTO music_overrides VALUES (?,?,?)', ('a'*22, 'performer', 'Edited performer'))
        records = [dict(spotify_track_uri='spotify:track:'+letter*22, ts=date, ms_played=ms,
                        master_metadata_track_name='Export title '+letter,
                        master_metadata_album_artist_name='Artist', master_metadata_album_album_name='Album')
                   for letter, date, ms in [('a','2026-11-01T10:00:00Z',30000),
                                            ('b','2026-11-01T10:01:00Z',60000),
                                            ('b','2026-11-01T10:02:00Z',29999),
                                            ('b','2026-01-01T10:00:00Z',60000)]]
        with zipfile.ZipFile(self.zip,'w') as z:
            z.writestr('Streaming_History_Audio_2026.json',json.dumps(records))
        import_history(self.zip,self.history)

    def payload(self,scope='all_listened'):
        return prepare(self.db,self.history,self.zip,self.now,scope)

    def test_all_history_includes_new_songs_and_preserves_editorial_details(self):
        payload = self.payload()
        self.assertEqual([r['track_id'] for r in payload['rows']],['b'*22,'a'*22])
        self.assertEqual([r['plays'] for r in payload['rows']],[1,1])
        self.assertEqual(payload['rows'][1]['track_name'],'Edited title')
        self.assertEqual(payload['rows'][1]['composer'],'Composer')
        self.assertEqual(payload['meta']['qualifying_plays'],2)
        self.assertNotIn('ms_played',json.dumps(payload))

    def test_catalog_scope_retains_zero_play_songs(self):
        rows = self.payload('catalog')['rows']
        self.assertEqual([(r['track_id'],r['plays']) for r in rows],[('a'*22,1),('c'*22,0)])

    def test_apply_preserves_other_tables_and_backup_and_is_idempotent(self):
        payload = self.payload()
        result = apply(self.db,payload,self.root/'backups')
        self.assertEqual(result['status'],'APPLIED')
        with closing(sqlite3.connect(result['backup'])) as backup:
            self.assertEqual(backup.execute('select count(*) from music_publication').fetchone()[0],0)
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertEqual(db.execute('select * from unrelated').fetchall(),[('preserve',)])
            self.assertEqual(db.execute('select count(*) from music_catalog').fetchone()[0],2)
            self.assertEqual(db.execute('select count(*) from music_overrides').fetchone()[0],1)
        self.assertEqual(apply(self.db,payload,self.root/'backups')['status'],'ALREADY_PRESENT')

    def test_concurrent_editorial_change_blocks_publication(self):
        payload = self.payload()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("update music_catalog set composer='New edit'")
        with self.assertRaisesRegex(ValueError,'Music changed'):
            apply(self.db,payload,self.root/'backups')
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertEqual(db.execute('select count(*) from music_publication').fetchone()[0],0)

    def test_duplicate_payload_ids_rejected(self):
        payload = self.payload()
        payload['rows'][1]['track_id'] = payload['rows'][0]['track_id']
        with self.assertRaises(ValueError):
            apply(self.db,payload,self.root/'backups')


if __name__ == '__main__':
    unittest.main()

