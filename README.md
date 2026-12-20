# gwms

Garmin wireless music sync.

Sync your own music to a Garmin watch over Wi-Fi, straight from a Mac on your home network. You don't need the phone, a cable or a streaming service.

gwms has four parts:

- **MinAmp Server** runs on a Mac. It shares a folder of DRM-free music (mp3 and m4a) over HTTPS, re-encodes songs to smaller files for the watch, and checks your folders against Apple Music playlists. See [server/README.md](server/README.md).
- **MinAmp** is a Connect IQ music app for the watch. It appears as a music provider and downloads your playlists whenever the watch syncs on your Wi-Fi. Tested on a Forerunner 965. See [watch/README.md](watch/README.md).
- **MinAmp Server menu bar app** is a small Mac app that runs and manages the server. See [menubar/README.md](menubar/README.md).
- **The phone page** is a phone-sized version of the menu bar app, served by the server at your hostname.

## How it works

1. Each subfolder of your music folder (default `~/Music/MinAmp`) is a playlist. Files directly in the music folder form one more playlist, named after the folder. You choose which playlists the watch gets.
2. The server shares them at a hostname such as `minamp.example.com`. A DNS-only record points that name at the Mac's LAN address, and Caddy gets a real certificate through a Cloudflare DNS challenge. Nothing is exposed to the internet.
3. Within about 30 seconds of a song landing in a folder, the server encodes it once into a cache (your files are never changed), so a sync only copies finished files. It serves the smaller copy: AAC at 80 kbps by default, with Apple's encoder that comes with macOS.
4. The watch app asks for the playlists, downloads only new songs and removes deleted ones. A song in two playlists is stored once. Then it plays them in the watch's own music player.

The **drift check** compares a playlist folder with the Apple Music playlist of the same name. It lists songs you still need to add, and songs no longer in the playlist, which it moves to the Trash only after you confirm. For songs you bought, matched or uploaded, it can copy the Music app's own file into the folder.

Measured on a Forerunner 965 at home: about 0.2–0.4 MB/s. A 92-song playlist (277 MB as FLAME 96) took 33 minutes of downloading, and a 30-song sync used about 1% battery. The AAC 80 default is about 15% smaller than FLAME 96, so syncs are a little faster.

## Roadmap

Possible later work, none of it scheduled:

- **Album art on the watch.** The watch fetches images through Garmin's servers, which can't reach a home server. A workaround is to download the cover as raw bytes and build the image on the watch. See [NOTES.md](NOTES.md).
- **Open straight to the player.** The app now opens to its menu of playlists and **Sync now**.
- **A custom app icon** for the watch app and the menu bar.
- **Sync away from home,** through a tunnel. Not planned: the design keeps everything on the home network.

## What it does not do

- It does not download music from any service or remove DRM. It only shares files you put in the folder, and copies only your own copies from the Music app, never Apple Music subscription songs.
- It does not sync away from home. That would need a tunnel, which isn't planned.
- It is not on the Connect IQ Store. You build the watch app and copy it over USB.
- It is not affiliated with or endorsed by Garmin.

## Setup and deployment

Set everything up on the Mac that will run the server. It needs to stay on and awake while the watch syncs, and it needs a fixed LAN address.

### 1. What you need

| | Needed for | Install |
| --- | --- | --- |
| A Mac on the watch's Wi-Fi, macOS 15 or later | Everything | Give it a fixed address with a DHCP reservation on your router |
| [Homebrew](https://brew.sh) | Installing the tools below | See brew.sh |
| Xcode Command Line Tools | Building Caddy (and FLAME, if you want it) | `xcode-select --install` |
| Python 3.11 or later | The server | `brew install python` |
| Go | Building Caddy, once | `brew install go` |
| A domain on Cloudflare | The certificate (the watch accepts only publicly trusted ones) | Cloudflare dashboard |
| A Cloudflare API token | Caddy's DNS challenge | Cloudflare → My Profile → API Tokens: Zone → DNS → Edit, for that zone only |
| A Garmin watch with Connect IQ music support (API 3.2+) | The watch app | Only the Forerunner 965 has been tested |
| Connect IQ SDK, plus your watch's device files | Building the watch app | [SDK Manager](https://developer.garmin.com/connect-iq/sdk/) |
| Java 17 or later | Building the watch app | `brew install --cask temurin` |
| libmtp | Copying the app to the watch over USB | `brew install libmtp` |
| Xcode 16 or later | Building the menu bar app | Mac App Store |

Optional:

| | What it adds | Install |
| --- | --- | --- |
| [FLAME](https://github.com/marcoarment/flame) | mp3 encoding tuned for 64–128 kbps, if you prefer mp3 to the default AAC | `server/install.sh --with-flame` builds it into `server/tools/` |
| LAME | Standard mp3 encoding (`lame-vbr`, `lame-cbr` settings) | `brew install lame` |
| Apple Music on the Mac | The drift check and **Get from Music** | Built in. macOS asks once whether MinAmp may control Music. |

Without FLAME or LAME everything still works: the default encoding, AAC at 80 kbps, uses Apple's encoder, which comes with macOS.

### 2. DNS record

In Cloudflare, add an **A** record for your hostname (for example `minamp.example.com`) pointing at the Mac's LAN address, with the proxy **off** (DNS only, grey cloud). The name only works on your home network, and that's intended.

### 3. Server

```bash
cd server
./install.sh
```

The first run creates two files in `~/.config/minamp/` and stops:

- `server.toml`: settings, nothing secret. The music folder, port, encoding and playlists.
- `secrets.env`: secrets, readable only by you. It already contains a new random `MINAMP_TOKEN`, which the watch uses.

Edit `secrets.env`:

| Variable | Value |
| --- | --- |
| `MINAMP_DOMAIN` | Your hostname, for example `minamp.example.com` |
| `CF_API_TOKEN` | The Cloudflare API token |
| `MINAMP_WEB_PASSWORD` | Optional. A password of 8 or more characters for the phone page; leave it empty to turn the page off. |

Then run `./install.sh` again (add `--with-flame` to also build FLAME). It builds Caddy (once), creates the music folder and starts two launchd agents that also run at login:

- `local.minamp.server`: the music server, on `127.0.0.1:8765`
- `local.minamp.caddy`: HTTPS for your hostname, forwarding to the server

Check it from the Mac (this doesn't print the token):

```bash
cd server
set -a; source ~/.config/minamp/secrets.env; set +a
print -r -- "header = \"Authorization: Bearer $MINAMP_TOKEN\"" | curl -s -K - "https://$MINAMP_DOMAIN/v1/playlists"
```

You should see `{"playlists": [...], "encoding": 0}`.

### 4. Music

Make a folder per playlist in `~/Music/MinAmp` and put mp3 or m4a files in it, or use **New Playlist** and **Add Songs** in the menu bar app. To keep a playlist in step with Apple Music, name the folder exactly like the Apple Music playlist and run **Check Drift**.

New songs are encoded in the background, about 2–3 seconds each. A song appears to the watch once its copy is ready.

### 5. Menu bar app

```bash
cd menubar
xcodebuild -project "MinAmp Server.xcodeproj" -scheme "MinAmp Server" -configuration Release -derivedDataPath build build
cp -R "build/Build/Products/Release/MinAmp Server.app" ~/Applications/
open ~/Applications/"MinAmp Server.app"
```

It finds the server through the launchd agent, so install the server first. To start it at login: System Settings → General → Login Items.

### 6. Watch app

1. Make a developer key once, and keep it: a build signed with another key can't update the installed app. See [watch/README.md](watch/README.md#requirements).
2. Build. `build.sh` builds the server address and token from `secrets.env` into the app, because Garmin Connect can't edit settings for a sideloaded app.

   ```bash
   cd watch
   ./build.sh
   ```

3. Copy `bin/MinAmp.prg` to `GARMIN/Apps` on the watch over USB. See [watch/README.md](watch/README.md#install).
4. On the watch: make sure it knows your home Wi-Fi, open Music, choose **MinAmp** as the provider, then **Sync now**.

Rebuild and copy the app again whenever `MINAMP_DOMAIN` or `MINAMP_TOKEN` changes. If the watch still uses the old address afterwards, delete the app's saved settings file; see [watch/README.md](watch/README.md#troubleshooting). Anyone with your `.prg` file has your token, so don't share it.

### 7. Phone page

With `MINAMP_WEB_PASSWORD` set, open `https://<your hostname>/` on your phone, on home Wi-Fi, and sign in. The phone stays signed in for 90 days. Start, stop and choosing the music folder are only in the menu bar app.

### Moving to another Mac

1. Copy `~/.config/minamp/` to the new Mac (keep `secrets.env` and `developer_key.der` private), and copy your music folder.
2. Clone the repository and run `server/install.sh`, then build the menu bar app.
3. Point the DNS record at the new Mac's LAN address.
4. On the old Mac, run `server/uninstall.sh`.

The token and hostname stay the same, so the watch needs no rebuild. The first sync from the new Mac downloads nothing that's already on the watch, as long as the files are the same and the encoding setting matches.

### Updating

```bash
git pull
cd server && ./install.sh          # restarts the server and Caddy
```

Rebuild the menu bar app and the watch app if their folders changed.

### Uninstall

`server/uninstall.sh` stops and removes the launchd agents, then prints how to delete the config, logs and cache. Your music is never touched.

## Secrets

The repository holds no secrets. The server reads its token, web password and Cloudflare token from environment variables (`MINAMP_TOKEN`, `MINAMP_WEB_PASSWORD`, `CF_API_TOKEN`), which the launchd jobs load from `~/.config/minamp/secrets.env`, a file only you can read. See [server/secrets.env.example](server/secrets.env.example). The watch build writes the token only into git-ignored `watch/gen/` and `watch/bin/`. The Connect IQ developer key also stays in `~/.config/minamp/`.

## Repository layout

```
server/   Python server, encoding, drift check, control tool, phone page, Caddy config, launchd setup, tests
watch/    Connect IQ music provider app, and the USB copy helper (watch/tools)
menubar/  Menu bar app for the Mac (SwiftUI)
docs/     Verification checklist
NOTES.md  What the feasibility spike found, and lessons for the watch app
```

## License

MIT. See [LICENSE](LICENSE). FLAME, which `install.sh --with-flame` can download and build, is LGPL and isn't part of this repository.
