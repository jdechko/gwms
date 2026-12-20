# gwms notes

## Spike results (19 Dec 2026, Forerunner 965, firmware 29.52, Connect IQ 6.0.4)

The spike's throwaway code (a file server and a test watch app) was removed once the real server and app replaced it; it is in the git history. The USB sideload helper it produced is now `watch/tools/ciqsend.c`.

| Question | Result |
| --- | --- |
| Watch accepts the server's HTTPS certificate | Yes. Let's Encrypt certificate for `music.example.com` via Cloudflare DNS-01; the watch connected over TLS 1.2. |
| Request reaches a name that resolves to a private LAN address | Yes. `music.example.com` → 192.168.1.10 (DNS only). The home router passes the private answer; no rebinding block. |
| Sync runs over Wi-Fi | Yes. Requests came straight from the watch (192.168.1.20, user agent `Garmin Forerunner 965/29.52`), not through the phone. |
| Sync starts from the watch | Yes, from the app's own screen (START, later the hold-UP menu) via `Communications.startSync()`. Not tried from the watch's Music settings menu. |
| Audio formats | mp3 (44.1 kHz stereo) and m4a/AAC (44.1 kHz stereo, including a 256 kbps file) download and play. mp3 and m4a are all that is needed; raw AAC is not required. |

## Facts learned (use in step 3)

- The download callback returns a `Media.ContentRef` whose ID is a **Number**. Store it as a Number. A text copy does not match the cache and `getCachedContentObj` throws, which shows as "Media Error Occurred".
- After a sync finishes, the watch calls `onStopSync` on a **new** sync delegate. Do not save state there.
- `getSyncDelegate` is called several times per sync; keep no state in the delegate between calls.
- Opening the app from the app list shows the playback configuration view. `Media.startPlayback(null)` hands over to the system player. Closing the view (`popView`) only exits the app.
- Hold UP on the 965 reaches `BehaviorDelegate.onMenu()`; the app menu lives there.
- `PLAYBACK_CONTROL_SKIP_FORWARD/BACKWARD` are 30-second jumps. Track skipping is `PLAYBACK_CONTROL_NEXT/PREVIOUS`.
- `Media.SyncDelegate` is deprecated; use `Communications.SyncDelegate`.
- Sideloaded apps log `System.println` output to `GARMIN/Apps/LOGS/<PRGNAME>.TXT` if that file exists. Crashes go to `GARMIN/Apps/LOGS/CIQ_LOG.YML`.
- libmtp's path lookup fails on Garmin folders; `ciqsend` sends by parent object ID (`GARMIN/Apps` was 16777230 on this watch).
- Building needs a Java runtime (Temurin 21 installed).

## Open items

- **Album art:** the watch does not read artwork embedded in m4a/mp3 files. The app must fetch an image and call `Media.setAlbumArt`. The server can extract the cover from each file and serve it. Planned for steps 2 and 3.
- **Wired sync:** a Connect IQ audio app can only receive music by web download. Files copied over USB go to the watch's own music library (the "My Music" source), which a separate USB copy script can handle.
- **Open straight to the player (undecided):** the player is system UI, so the app menu (Sync now, info) needs another way in. Options: open the player only when tracks exist with hold UP at launch for the menu; the watch's music settings entry for the provider; or the player's library button (behaviour undocumented, needs a test).
- **Disappearing buttons:** seen once in the spike; likely playback ending after the last track. Recheck with repeat on.

## Later ideas (not in scope)

- Phone control through the Connect IQ iOS companion SDK: Bluetooth messages only, no file transfer; needs a native iOS app. A web page on the server would do the same job more simply. Parked: the real need is keeping the watch in step with the Apple Music workout playlist, which the drift check covers.

## Album art (shelved)

- The watch doesn't show covers embedded in files for app music, so the app has to set them with `Media.setAlbumArt`.
- `makeImageRequest`, the only call that returns an image, goes through Garmin's servers. They can't reach a server on a home network, so every request ends in 404 and never reaches our server. The watch log showed this on 19 December 2026.
- Possible fix: the server sends each cover as raw pixels. The watch downloads them directly with `HTTP_RESPONSE_CONTENT_TYPE_OCTET_STREAM` (Connect IQ 6.0.3 or later; the watch has 6.0.4) and draws them into a bitmap.
- The server already provides covers (`/v1/tracks/{id}/art`, the `art` ID in track listings). The watch's cover code is kept, turned off with `ART_ENABLED` in `Sync.mc`.

