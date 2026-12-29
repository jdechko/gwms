# MinAmp Server menu bar app

A small macOS app for the Mac that runs MinAmp Server. It lives in the menu bar (no Dock icon) and opens one window, where you can:

- start, stop and restart the server
- choose the music folder and the encoding
- make playlists and pick which ones the watch gets (each folder in the music folder is a playlist)
- open a playlist's folder in Finder from its right-click menu
- turn on launch at login
- change the phone page's password (Server page); the user name is `MinAmp`
- add MP3 and M4A files to a playlist with **Add Songs…** or by dropping them on its page
- run the drift check, and copy songs you own from the Music app into a playlist's folder
- see each song's state: in Apple Music, in the folder, on the watch (from the watch's last sync report)

The app has no logic of its own. Every action runs `server/scripts/minamp`, which prints JSON. The app finds the server folder from the launchd agent that `server/install.sh` writes, so install the server first. The window never shows the token or other secrets.

## Build and install

Needs Xcode 16 or later and macOS 15.

```bash
cd menubar
xcodebuild -project "MinAmp Server.xcodeproj" -scheme "MinAmp Server" -configuration Release -derivedDataPath build build
rm -rf ~/Applications/"MinAmp Server.app" && cp -R "build/Build/Products/Release/MinAmp Server.app" ~/Applications/
open ~/Applications/"MinAmp Server.app"
```

Or open the project in Xcode and run it.

The first time the app reads your playlists, macOS asks whether MinAmp Server may control Music. Allow it, or the playlist list stays empty. To change it later: System Settings > Privacy & Security > Automation.

To start the app at login, turn on **Launch at login** on the Server page.

Opening the app while it is running opens its window.

## Copying songs from the Music app

For a missing song, **Get from Music** copies the Music app's own file into the playlist's folder. If the song is only in iCloud and you bought, matched or uploaded it, Music downloads it first. Apple Music subscription songs and protected files are never copied. The app never downloads music from any other source.
