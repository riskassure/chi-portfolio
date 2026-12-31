# Listening-history ranking (current workflow)

## Scheduled export and review

The request task checks daily at 9 a.m. Pacific. Starting December 1, 2026,
it requests Extended Streaming History on the first eligible run each month.
It uses the signed-in Spotify session and checks for an existing or pending
request before submitting. November is already complete.

The export and review task checks Gmail every six hours. When Spotify sends a
new Extended Streaming History export, the task downloads and validates the ZIP,
deduplicates it by checksum, and prepares a separate local review database using
the existing catalog. Private state and review artifacts belong in ignored
`dist/spotify-monthly/`. The chat receives the top ten, play counts, rank changes
where comparison is available, coverage dates, and a link to the full rankings.

Publication requires Chi's approval and a fresh check for live changes. The
first new export will verify scheduled access to Gmail, the signed-in browser,
and the local project. The task reports any step that needs Chi's help.

## Ranking and reviewed publication

The owner selected the existing catalog/playlists only on November 2, 2026.
The page now ranks the 2,461 existing catalog songs by duration-verified personal
listening history, rather than Spotify's top-50 affinity ranking. Only records
lasting at least 30 seconds count, within the preceding six calendar months in
UTC. Ties use total qualifying listening time, then exact Spotify track ID.
Songs without qualifying plays remain after songs with plays. Songs outside the
existing catalog are excluded; alternate recordings are not matched by title.

`backend/music_history_update.py` prepares an aggregate JSON publication against
a consistent live snapshot and an imported private history database. It preserves
the source catalog and editorial overrides. Application checks the reviewed music
tables for concurrent changes, creates and verifies a full backup, and replaces
only `music_publication` and `music_publication_meta` in one transaction.

For another update, preserve the original ZIP and keep raw listening data outside
Git. Import with `services.music.spotify_history.import_history`, obtain a fresh
snapshot with `backend/download_live_database.py`, then run:

```powershell
python backend/music_history_update.py prepare --database SNAPSHOT.db --history PRIVATE_HISTORY.db --archive SPOTIFY.zip --scope catalog --output dist/music-publication.json
```

Replace the uppercase placeholders with actual paths; quote paths with spaces.
Use new output filenames. Review against a separate database copy with
`music_history_update.py apply --database REVIEW.db --payload dist/music-publication.json --backups dist/music-review-backups`.
Verify ranks, counts, history cutoff, pagination, and preservation of other tables.
After review, publication uses the existing private PythonAnywhere API and SSH
connections:

```powershell
python backend/publish_music_history.py --payload dist/music-publication.json --receipt dist/music-publication-receipt.json --apply
```

This helper disables only matching `services.music.spotify_top` scheduled tasks
and records their previous configuration in the receipt before applying. It
does not upload raw listening records, replace the live database, or reload code.
If a result is uncertain, inspect the live API and receipt before retrying; an
affinity task may already be disabled. Backup tasks are left unchanged.
No monthly importer or daily rolling-history job is installed by this command.
The displayed counts remain a snapshot until another reviewed update is published.
Do not reenable the old top-50 job or use its local **Update now** endpoint: it
would replace the listening-history ranking. Obtain fresh exports for new plays.

November 2 publication: 2,461 songs, 415 with qualifying plays, 1,287 qualifying
catalog plays; history through November 1 at 22:01:25 UTC. Production task
1550031 (the former daily top-50 refresh) was disabled and verified before
publication. The nightly database backup task was not changed. All 25 public API
pages matched the reviewed rows and metadata; the music page returned HTTP 200.
Local receipt: `dist/spotify-review/publication-receipt.json`.
Server backup: `/home/cwoo/backups/before-music-history-71afc7aac642453e840bab34c17e365e.db`.
The private history import added 1,012 records after a verified private backup;
the ZIP fingerprint was recorded to prevent duplicate automatic imports. The
normal conservative bring-home helper installed the published ranking in a new
local working copy, preserving previous copies and one local photo-import draft.

## Previous automatic Spotify top tracks workflow

Source context: `backend/src/services/music`. Bare filenames and
relative implementation paths below refer to that source directory.

The previous API connection uses read-only `user-top-read` permission, not
exported listening history. It reads up to 50 tracks in Spotify's `medium_term`
ranking (approximately six months), preserving Spotify's returned order. This
is an affinity ranking, not an exact count of plays or a complete listening log.
The developer app owner must have Spotify Premium under current development-mode
rules.

1. In the Spotify developer dashboard, register the exact redirect URI:
   `http://127.0.0.1:5001/api/music/spotify/callback`.
2. Run the local website with helper option 6 and sign in as admin.
3. Open `/api/music/spotify/connect`, enter the Client ID, and approve Spotify.
   No Client Secret is needed. Credentials stay outside the repository.
4. Return to the music page and choose Update now. A successful refresh replaces
   only the derived ranking. Original catalog rows and editorial overrides stay.

Refresh is due after 24 hours, retains the last successful catalog on errors or
empty/malformed responses, and respects Spotify rate-limit backoff. Update now
can bypass the daily timer but cannot bypass rate-limit backoff. The worker uses
an exclusive SQLite lock to prevent simultaneous token refresh/publication jobs.
No browser request by a visitor contacts Spotify or changes the ranking.

The page shows Spotify ranking, source window and last update, omitting exact
play counts and playlist membership for this source. Local and production use
separate databases and need separate jobs. No schedule is installed automatically
by running the web server or deploying this code.

For local automation, run `backend/install_music_schedule.ps1` after connecting.
It replaces the previous task of the same name and targets the current working
copy recorded by the helper. Reinstall after switching working database copies (option 8 reminds you when it replaced the local ranking with the live one).
It checks every 15 minutes while logged in, refreshing only when 24 hours are due.

For PythonAnywhere, first install the authorized token securely outside the
repository (and do not run the local job using that same refresh token afterward).
Set `SPOTIFY_TOKEN_PATH` to its absolute private path. Then configure a daily task:

```
cd /home/cwoo/chi-portfolio/backend/src && SPOTIFY_TOKEN_PATH=/home/cwoo/.config/chi-portfolio/spotify-tokens.json /home/cwoo/.virtualenvs/chi-portfolio/bin/python -m services.music.spotify_top --database /home/cwoo/chi-portfolio/backend/portfolio.db
```

The CLI requires an explicit existing database; it never creates a missing
portfolio database. Production setup requires deployment, private token
installation, an initial refresh verification, and daily task activation.
Spotify may require reauthorization later; if refresh is rejected, follow
[Renewing the Spotify sign-in](../../administration/SPOTIFY_RENEWAL.md). Never commit, paste into chat, or place tokens in a deployment package.

References: https://developer.spotify.com/documentation/web-api/reference/get-users-top-artists-and-tracks
and https://developer.spotify.com/documentation/web-api/tutorials/refreshing-tokens

## Historical implementation (not the current connection flow)

Shared catalog tables and queries live in `music_catalog.py`. The older
export-history publication algorithm lives in `history_publication.py`;
`spotify_jobs.py` imports it directly. The existing `music_catalog.publish(...)`
entry point is retained as a lazy compatibility wrapper. Current top-track
refresh and catalog reading do not import the historical export modules.
This separation does not change database schemas, ranking algorithms, or schedules.
Deploy these three Python files together when publishing this refactor, including
the new `history_publication.py`. These three files were deployed together on
October 18, 2026; the public music API and page passed verification.

The notes below describe the older export-based ranking retained for reference.
Its playlist/recent-history scopes are not requested by the new connection.

# Spotify connection (local development)

Authorization, token refresh, history import, playlist synchronization and ranked
catalog publication are implemented. The local Windows task can collect activity
every 15 minutes and publish when seven days have elapsed since the last success.

1. Run `python -B app.py` from `backend/src` and serve the frontend on port 5500.
2. In the Spotify developer app, allow this exact redirect:
   `http://127.0.0.1:5000/api/music/spotify/callback`.
3. Open `http://127.0.0.1:5000/api/music/spotify/connect`.
4. If your admin session is missing, the setup page asks for your existing
   portfolio admin password directly on the backend. This avoids cross-origin
   login cookie issues. An existing admin session proceeds without another login.
5. Enter the app's **Client ID**, then approve the requested read permissions on
   Spotify. PKCE requires no Client Secret. The callback shows connection status.

On Windows, tokens are stored in
`%LOCALAPPDATA%/chi-portfolio/spotify-tokens.json`, outside the repository and the
static server's directory. This is a local credential file: do not share it.
On other platforms the fallback is `~/.local/share/chi-portfolio/`.
The directory inherits the Windows user profile's permissions. Tokens are not
encrypted by this implementation. Delete the file and revoke the app in Spotify
account settings to disconnect fully.

Setup routes require a local admin session and the exact loopback host/port above;
they are disabled when `FLASK_ENV=production`. Pending authorizations expire after
10 minutes and are held in process memory; restart/reload requires reconnecting.
No credentials are returned in the connection-status response or stored in Flask
cookies. A saved connection does not prove Spotify has not revoked authorization;
an API operation must validate it. Refresh rejection requires reconnecting.

Validation: `python -B -m unittest discover -s backend/tests -p 'test_spotify_auth.py'`
from the repository root. Tests use temporary files and mocked Spotify responses.
Real account authorization still requires the owner's browser.

## Import listening history

From `backend/src`, run:

```powershell
python -B -m services.music.spotify_history C:/path/to/my_spotify_data.zip --minimum-ms 30000
```

The ZIP is read in place without extracting files. Only Spotify track IDs, UTC
end timestamps, and listening durations are stored in `spotify-history.db` beside
the private token file. IP addresses, devices, locations and other export fields
are not stored. Podcast and other records without track URIs are excluded.
The entire available music history is retained privately for later recalculation.

### Automatic download import

The installed task and **Update now** also check the Windows user's
`~/Downloads` folder (on this laptop, `C:/Users/riska/Downloads`). Request and
download Extended Streaming History yourself; Spotify's export request and
download are not automated. Leave `spotify` in the ZIP filename, for example
`my_spotify_data.zip` or `my_spotify_data (1).zip`. Other ZIPs are ignored.
The existing 15-minute task picks it up while logged in and online, or you can
press **Update now**. Files modified within the last minute or accompanied by
download-in-progress files are deferred to a later check.

SHA-256 fingerprints in the private history database identify previously imported
contents, even when renamed. Recording the fingerprint and marking publication
pending happen in the same transaction as the history import. New archives force
a ranking refresh without waiting a week; failed Spotify requests keep that refresh
pending for retry. The same completed archive does not repeatedly trigger refreshes.
Malformed archives are left untouched and reported to the admin; corrected files
can be retried. Originals are never moved, deleted, or extracted. Archives must be
at most 512 MiB, with individual history JSON files at most 100 MiB.
Exact repeated `(track ID, end timestamp, duration)` tuples count once, including
across imports. Malformed track records roll back the import.

The confirmed counting rule is at least 30 seconds per record. Rankings use the
last six calendar months in UTC, inclusive start and exclusive end, based on the
export's end timestamps. Equal play counts sort by total listening duration then
track ID. This is a site-specific counting rule, not Spotify's affinity ranking.
The command reports a preview against the existing catalog using exact track ID
matches; alternate releases may have different IDs. It does not publish rankings
or modify the catalog. It reports the latest imported timestamp so an older export
is not mistaken for coverage through today.

Run all Spotify tests with:
`python -B -m unittest discover -s backend/tests -p 'test_spotify*.py'`
from the repository root.

## Publish and schedule locally

From `backend/src`, run `python -B -m services.music.spotify_jobs --refresh` for
an immediate playlist sync and ranked publication. Without `--refresh`, each run
collects recent activity and only publishes if the last publication is a week old.
Run `backend/install_music_schedule.ps1` in PowerShell to register the current
user's **Chi Portfolio Spotify Refresh** task. It runs with `pythonw.exe` without
opening a console, at logon and every 15 minutes while the user is logged in.
The laptop must be awake and online. This does not deploy the website or change
power settings. The job runs independently of Flask and the frontend server.
Disable it with `Disable-ScheduledTask -TaskName 'Chi Portfolio Spotify Refresh'`.

After a shutdown, the sign-in trigger checks the persisted last successful
publication immediately. If seven days have elapsed, that run publishes the missed
weekly update; it does not wait for another weekly date. This is a per-user task,
so it runs after Windows sign-in, not on the lock screen before anyone logs in.
`StartWhenAvailable` catches missed scheduled starts, and the task requires a
network connection. Failed runs retry every five minutes up to three times, in
addition to the regular 15-minute schedule. Temporary network/local failures use
a five-minute backoff; Spotify HTTP failures retain the longer one-hour minimum
and any longer Retry-After. No update can succeed while Spotify is unreachable or
reauthorization is required.

The music page's admin controls include **Update now**. It performs a full playlist
and ranking refresh even if the weekly update is not due, using an authenticated,
CSRF-protected POST to `/api/music/spotify/refresh`. The button shows progress and
reloads the displayed catalog after success. A concurrent update or a Spotify
retry window is reported without launching duplicate work or bypassing throttling.
The manual and scheduled paths share the same cross-process SQLite lock. Manual
updates require the local backend to be running; scheduled updates do not.

The scheduler code checks the seven-day interval itself, so a missed weekly run
can be performed by the next successful run. A separate SQLite lock prevents
overlapping jobs. Spotify HTTP failures back off for at least an hour (respecting a
longer Retry-After) and retain the previous publication. Completed playlists are
cached by snapshot ID privately; failed partial playlist reads are never cached.
Current playlists returning 403/404 are excluded and the publication reports how
many could not be accessed. Transient or rate-limit failures abort publication.

`music_publication` and `music_publication_meta` in the catalog database hold the
published snapshot. The original catalog is preserved. Its row count at first
publication becomes the persistent target N (2,461 for this site); eligible songs
are unique Spotify track IDs across accessible current playlists. Ranking uses
verified six-month play counts, then duration, then track ID. Zero-count tracks
fill remaining slots. Spotify-provided relinking IDs can match older history;
we do not infer alternate-recording matches from titles. Source playlist membership
is preserved for every candidate. Existing curated metadata and later admin edits
are retained; composer fields for new API tracks remain blank rather than guessing.

The music API filters and sorts the published list before pagination. The site
shows 25 records per page, rank, play count, publication date, window and the latest
export timestamp. Search/filtering stays within the top N published list.
Only aggregate counts and catalog metadata are published; raw history and tokens
remain private. `/api/music/spotify/status` is accessible only to the local admin.

**Duration limitation:** recently-played API events have no listening duration and
their timestamps are not interchangeable with export end timestamps. They are
stored separately in `recent_activity`, deduplicated by track ID and played_at,
and NEVER added to duration-verified counts. Future exports are still required to
verify new 30-second plays; downloaded ZIPs are now imported automatically. Automatic publication refreshes membership and the
rolling window, but cannot invent missing listening durations. The API also cannot
guarantee complete collection after sleep/offline gaps. The public history-through
date makes the export cutoff visible.

References:
- https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow
- https://developer.spotify.com/documentation/web-api/tutorials/refreshing-tokens
