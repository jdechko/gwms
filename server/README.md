# Server

A small Python server that shares one folder of music with the watch app over HTTPS. It runs on a Mac on your home network. Caddy sits in front of it and gets a real certificate from Let's Encrypt, which the watch needs.

The server only shares files you put in the folder. It never downloads music or touches DRM.

## What it serves

Pick any folder. Its own `.mp3` and `.m4a` files are the main playlist, named after the folder. Each subfolder is an extra playlist.

To offer only some of them, list their names in `playlists` in `server.toml`. The folder's own name stands for its main playlist. Without the list, every folder is offered. The menu bar app edits this list.

| Request | Returns |
| --- | --- |
| `GET /v1/playlists` | `{playlists: [{id, name, trackCount}], encoding}`. `encoding` counts songs still being encoded, which aren't listed yet. |
| `GET /v1/playlists/{id}` | `{id, tracks: [{id, title, artist, album, durationSec, bytes, hash, art, format}]}` |
| `GET /v1/playlists/{id}?limit=M&offset=N` | One page of up to 100 tracks with only `{id, title, artist, album, bytes, format, art}`, plus `total` and `next` (the next offset, or null). The watch reads 20 at a time, because it rejects a large reply (error -402). |
| `GET /v1/tracks/{id}` | The audio file. Supports `Range`. |
| `GET /v1/tracks/{id}/art?size=N` | The embedded cover, scaled to fit N×N as JPEG. Omit `size` for the original. |
| `POST /v1/watch/state` | Takes `{playlists: {id: [trackId]}, syncedAt, result}` from the watch after each sync. The watch cuts request bodies off at about 2 KB, so it sends the report in parts with `part` and `parts` (60 track IDs each); the server joins them and saves the report when the last part arrives. |

Lists come wrapped in an object, because Connect IQ only accepts a JSON object at the top level.

Every request needs `Authorization: Bearer <MINAMP_TOKEN>`. The art request alone may pass it as `?token=` instead, because the watch's image download can't send headers. `art` in a track listing is a short hash of its cover (empty if none), so tracks that share a cover share one copy on the watch. Five wrong tokens in ten minutes block that client for ten minutes.

Track IDs come from each file's SHA-256, so renaming a file doesn't change its ID. Tags are read once and cached until the file changes.

## Requirements

- macOS, with Python 3.11 or later and Go (`brew install python go`). Go is only used to build Caddy.
- A domain on Cloudflare.
- A Cloudflare API token with Zone → DNS → Edit, limited to that zone.
- A DNS-only A record (grey cloud) pointing a hostname at the Mac's LAN address. Give the Mac a fixed address (a DHCP reservation) on your router.

Nothing is exposed to the internet: the name resolves to a private address, and the certificate comes through a DNS challenge.

## Setup

```bash
./install.sh
```

The first run creates two files and stops:

- `~/.config/minamp/server.toml`: settings with nothing secret in them, such as the music folder and port.
- `~/.config/minamp/secrets.env`: secrets, readable only by you. It already contains a new `MINAMP_TOKEN`.

Set `MINAMP_DOMAIN` and `CF_API_TOKEN` in `secrets.env`, then run `./install.sh` again. It builds Caddy if needed and starts two launchd agents that run at login:

- `local.minamp.server`: the Python server, on `127.0.0.1:8765`.
- `local.minamp.caddy`: HTTPS for your domain, forwarding to the server.

Secrets are only ever passed to the programs as environment variables. The repository holds no secrets: `secrets.env.example` shows the variable names.

To see the token, for example to paste it into the watch app's settings:

```bash
grep MINAMP_TOKEN ~/.config/minamp/secrets.env
```

## Encoding

The server re-encodes songs to smaller files for the watch. They sync faster and take less storage. Your music folder is never changed: each song is encoded once into the cache, then served in place of the original.

Set `encode` in `server.toml`:

| Setting | What the watch gets |
| --- | --- |
| `auto` (default) | AAC (m4a) at 80 kbps, with Apple's encoder through `afconvert`, which comes with macOS |
| `original` | The original files |
| `aac:<kbps>` | AAC at about this bitrate, for example `aac:96` |
| `flame:<kbps>` | FLAME at a fixed bitrate, for example `flame:80` |
| `lame-vbr:<0-9>` | LAME variable bitrate; lower is better and larger |
| `lame-cbr:<kbps>` | LAME at a fixed bitrate |

AAC 80 was picked by ear over FLAME 96, LAME VBR 96 and FLAME 80 on open-ear headphones, and is the smallest of those (about 2.3 MB for a 4-minute song). For mp3 instead, [FLAME](https://github.com/marcoarment/flame) is a version of LAME tuned for 64–128 kbps: build it with `./install.sh --with-flame`. For standard LAME, run `brew install lame`.

How it behaves:

- The server checks the folders every 30 seconds and encodes new songs in the background, a few at a time, so they're ready before the watch syncs. A new song appears to the watch once its copy is ready.
- While songs are still encoding, the watch deletes nothing; a later sync catches up.
- After a settings change, each song keeps its old copy until the new one is ready, so the watch swaps copies without a gap.
- A song that fails to encode is served as the original file, and the log names it.
- An mp3 or m4a that is already within 32 kbps of the target is served as it is.
- Changing the setting gives every song a new ID, so the next sync replaces the copies on the watch. Unused copies are deleted from the cache.
- Tags are copied to the encoded file. Cover art still comes from the original.

The server applies a change to `encode`, `music_root` or `playlists` in `server.toml` by itself within a few seconds, without a restart, so a sync in progress isn't cut off. Its log names the encoder it chose.

## Everyday use

- Add or remove files in the music folder. The server notices within a few seconds.
- Restart the server: `launchctl kickstart -k gui/$UID/local.minamp.server`
- Sync summary: `scripts/synclog` shows the last sync's tracks, size, speed and failures; `scripts/synclog --all` lists every sync.
- Logs: `~/Library/Logs/minamp/`. `server.log` rotates at 1 MB and keeps 5 files. It records only the method, the path (IDs only), the status, the size and the time.

### Phone page

Sign in with the user name `MinAmp` and your web password. Change the password on the page's Server tab, or in the menu bar app if you've forgotten it. A change signs out your other devices.

`https://<MINAMP_DOMAIN>/` is a phone-sized version of the menu bar app, on your home Wi-Fi. It has playlist switches, New Playlist, Add Songs (uploads MP3 and M4A files from the phone, up to 300 MB each), the per-song table, Check Drift, Get from Music, the encoding setting, and Restart.

- Set `MINAMP_WEB_PASSWORD` in `secrets.env` (at least 8 characters, separate from the watch's token), then restart the server. Without it the page is off.
- Signing in keeps the phone signed in for 90 days. Changing the password signs every phone out. Five wrong passwords in ten minutes block that device for ten minutes.
- Start, stop and the music folder are only in the menu bar app: the page runs inside the server.
- The first time the page reads Apple Music, the Mac asks whether the server may control Music.

### Control tool

`scripts/minamp` is what the menu bar app runs. Every command prints JSON and never prints secrets:

```bash
scripts/minamp status                     # server, settings, folders, last watch report
scripts/minamp server restart             # also start, stop (music server and Caddy, through launchd)
scripts/minamp tracks Workout             # each song: in Apple Music, in the folder, on the watch
scripts/minamp drift Workout             # the drift check for the playlist's own folder; --remove trashes the extras
scripts/minamp set-playlists Workout Chill   # or --all; creates missing folders
scripts/minamp set-encode flame:80        # also set-folder PATH; a running server applies them within seconds
scripts/minamp new-playlist Running       # makes the folder and offers it to the watch
scripts/minamp add-files Running ~/Desktop/*.mp3   # copies MP3 and M4A files in
```

### Drift check

This compares an Apple Music playlist with the music folder:

```bash
scripts/drift Workout             # report only
scripts/drift Workout --remove    # also move files not in the playlist to the Trash
scripts/drift Workout --folder ~/Music/Other --json
```

It matches songs on title and artist. It ignores case, accents, punctuation, "feat." credits and remaster or edit notes. It lists songs missing from the folder, which you add yourself, and files no longer in the playlist. The first run asks permission to control the Music app.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -t .
```

## Uninstall

```bash
./uninstall.sh
```

This stops and removes both agents, and prints the commands to delete the config, logs and cache as well. Your music is never touched.
