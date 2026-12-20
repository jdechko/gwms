# Watch app

A Connect IQ music provider for the Forerunner 965. It syncs the server's playlists over Wi-Fi and plays them in the watch's own music player.

## What it does

- **Sync:** reads the playlists from the server, deletes tracks that are no longer listed, and downloads only new ones. A failed track is retried once; if the connection is gone, the sync stops instead of trying every track. It also checks its records against the files on the watch, so a missing file downloads again and a stray file is deleted. It stops adding tracks when the watch's music storage is nearly full, leaving 20 MB free. Progress is saved after each track, so an interrupted sync picks up where it left off next time.
- **Report:** at the end of every sync, successful or not, it sends the track IDs on the watch to the server (`POST /v1/watch/state`).
- **Cover art:** off for now. The watch sends image downloads through Garmin's servers, which can't reach a home server. See NOTES.md.
- **Play:** plays the chosen playlist. The player always shows play/pause and has room for one more button on its main screen, which is next. Previous, shuffle and repeat are in its menu.
- **App screen:** lists the playlists with their track counts. Select one to play it. "Sync now" starts a sync and shows the last result.

## Settings

| Setting | Meaning |
| --- | --- |
| Server URL | `https://` plus your `MINAMP_DOMAIN` |
| Token | Your `MINAMP_TOKEN` |
| Playlists | Names to sync, separated by commas. Leave it empty to sync all of them. |

Garmin Connect can't edit settings for a sideloaded app. `build.sh` therefore builds your values in as the defaults. It reads them from `~/.config/minamp/secrets.env`, and from `MINAMP_WATCH_PLAYLISTS` if that is set. The values go only into `gen/` and `bin/`, which git ignores. Anyone with your `.prg` file has your token, so don't share the file.

## Requirements

- The [Connect IQ SDK](https://developer.garmin.com/connect-iq/sdk/) and the Forerunner 965 device files, installed with the SDK Manager.
- Java 17 or later, for example `brew install --cask temurin`.
- libmtp, to copy the app to the watch over USB on macOS: `brew install libmtp`.
- A developer key, kept outside the repository:

  ```bash
  mkdir -p ~/.config/minamp
  openssl genrsa -out /tmp/dk.pem 4096
  openssl pkcs8 -topk8 -inform PEM -outform DER -in /tmp/dk.pem -out ~/.config/minamp/developer_key.der -nocrypt
  rm /tmp/dk.pem && chmod 600 ~/.config/minamp/developer_key.der
  ```

  Keep this key. A build signed with a different key can't update the installed app; you'd have to delete the app and sync everything again.

## Build

```bash
./build.sh
```

The output is `bin/MinAmp.prg`. To use a different device, set `DEVICE` (for example `DEVICE=fr955 ./build.sh`) and add that device to `manifest.xml`.

## Install

1. Connect the watch with its USB cable and wait a few seconds.
2. Quit Garmin Express and anything else that might grab the watch.
3. Copy the app to `GARMIN/Apps` on the watch. On macOS, use the helper in `tools`:

   ```bash
   cc -o /tmp/ciqsend tools/ciqsend.c $(pkg-config --cflags --libs libmtp)
   mtp-files | grep -B1 -A3 '"Apps"'     # note the Apps folder's ID
   /tmp/ciqsend bin/MinAmp.prg MinAmp.prg <Apps folder ID>
   ```

   On Windows, or on a watch that shows up as a USB drive, copy the file into `GARMIN/Apps` directly.
4. Unplug the watch. The app installs within a few seconds.

## First sync

1. Make sure the watch knows your home Wi-Fi network (Settings → Wi-Fi).
2. Open Music on the watch, choose **MinAmp** as the music provider, then choose **Sync now**.
3. The watch shows progress and returns when the sync is done. Open MinAmp again and select the playlist to play it.

Downloads run at about 0.2–0.4 MB/s. With the server's default encoding (AAC 80 kbps, about 2.3 MB per song), a song takes 10–20 seconds, so a first sync of 100 songs takes about 25–30 minutes. Later syncs only fetch what changed.

## Troubleshooting

| Message | Cause and fix |
| --- | --- |
| Set the server URL and token | The secrets file was missing a value at build time. Fix it, rebuild and reinstall. |
| Wrong token | The token in the app doesn't match the server's. Rebuild after changing `MINAMP_TOKEN`. |
| Too many wrong tokens | The server blocks a client for 10 minutes after 5 wrong tokens. Wait, then sync again. |
| Server unreachable (code) | The watch couldn't reach the Mac. Check that Caddy is running and that the watch is on your home Wi-Fi. |
| Server not running (code) | Caddy answered but the music server is down. Restart it: `launchctl kickstart -k gui/$UID/local.minamp.server` |
| Connection lost; sync again (code) | Wi-Fi or the server dropped mid-sync. Sync again; finished tracks are kept. |
| Storage full | Some tracks didn't fit. Remove music from the watch or the playlist. |
| Server unreachable (0) right after changing the address | The watch kept the old address from an earlier install in `GARMIN/Apps/SETTINGS/<name>.SET`, which overrides the built-in default. Delete that file over USB (`mtp-files` lists it; `mtp-delfile -n <id>`), then sync. Songs and records are in a separate file and stay. |
| N tracks failed | Downloads failed twice. Sync again; only those tracks are fetched. |

The app's log is written to `GARMIN/Apps/LOGS/MinAmp.TXT` if that file exists on the watch. Create an empty file with that name to turn logging on. Crashes are recorded in `GARMIN/Apps/LOGS/CIQ_LOG.YML`.
