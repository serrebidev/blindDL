# Vendored musicdl

This directory contains musicdl from:

- Upstream: https://github.com/CharlesPikachu/musicdl
- Commit: `e204b2e2c3592d577b8e8443a407a2819dc07882`
- Commit date: 2026-11-19
- Upstream version: 2.14.2
- License: PolyForm Noncommercial License 1.0.0 (see `LICENSE`)

blindDL vendors this revision because upstream pins
`cryptography>=46.0.5,<47`, while that line has published security advisories.
The application instead declares and tests `cryptography>=50,<51`; no musicdl
source code is modified for that compatibility change.

## blindDL additions

Four extra source modules live under `modules/thirdpartysites/` and are wired
into `REGISTERED_MODULES`:

- `zvu4it.py` - `Zvu4ITMusicClient` (zvu4it.org, was zvu4no.org)
- `freemp3cloud.py` - `FreeMp3CloudMusicClient` (g2.freemp3cloud.com)
- `freeqobuz.py` - `FreeQobuzMusicClient` (Qobuz catalogue via the shared
  qbdlx free-token pool, no account needed)
- `mp3pm.py` - `Mp3PmMusicClient` (mp3.pm; written for blindDL, not a
  MusicGrabber port)

The first three are ports of source from
[MusicGrabber](https://gitlab.com/g33kphr33k/musicgrabber) (The Unlicense),
adapted to the musicdl `SongInfo`/`BaseMusicClient` contract. Their module
docstrings name the origin file. FreeQobuz depends on a third-party webhook
for its token pool and answers with no results when that pool is unreachable.

## Local fixes

The Qingting/Ximalaya search-type fix and the Node.js lookup fix are upstream
now. Still local: a single-thread search path in `sources/base.py`, silent
logging now closes each appended log file, preventing file-handle leaks, and
`modules/utils/appleutils.py` adds a cached developer token that picks the
newest JWT, refreshes on HTTP 401, retries throttled GETs, and sets request
timeouts. The Apple Music backend also follows playlist/album pagination and
tries modern AAC before legacy AAC.
