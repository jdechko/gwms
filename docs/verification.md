# Verification checklist

These are the step 4 tests: they prove that wireless sync transfers only what changed and fails cleanly. Run them in order. Each test says what to do on the Mac, what to do on the watch, and what you should see. Record the results in the table at the end.

## Before you start

Set these in a Terminal window:

```bash
M=~/Music/MinAmp
T=~/Music/"Test songs"      # at least 36 DRM-free mp3 or m4a files that aren't in $M
L=~/Library/Logs/minamp/server.log
S=~/Developer/Tools/gwms/server/scripts/synclog
```

- After every sync, run `$S` for a summary: tracks fetched, size, speed, failures and the watch's report. Any test requests you made with `curl` in the same 10 minutes count as part of that sync.
- Each new song is encoded before the watch can see it, which takes a few seconds per song. Run `tail -f $L` and wait for an `encoded` line per song before you sync.
- To log on the watch, create an empty `GARMIN/Apps/LOGS/MinAmp.TXT` on it. It records the `plan:`, `reconcile:` and `track … failed with <code>` lines.
- Use test songs that aren't already in the music folder: an identical copy would never transfer, because a song's ID comes from its content.

## 1. Simulator (optional)

1. Start the simulator:

   ```bash
   SDK=$(ls -d ~/Library/Application\ Support/Garmin/ConnectIQ/Sdks/connectiq-sdk-mac-* | tail -1)
   "$SDK/bin/connectiq" &
   ```

2. Run the app in it:

   ```bash
   cd ~/Developer/Tools/gwms/watch && "$SDK/bin/monkeydo" bin/MinAmp.prg fr965
   ```

3. Open MinAmp and choose **Sync now**. If the simulator doesn't start a sync, look for a sync option in its menus.
4. Expected: requests appear in `$L`, the menu shows track counts, and a track plays.

## 2. Add one song, remove one

1. Add a song to the music folder:

   ```bash
   cp -p "$T/$(ls "$T" | sed -n 36p)" "$M/"
   ```

2. Move one song out:

   ```bash
   H=$(ls "$M" | grep -m1 -E '\.(mp3|m4a)$')   # the first song in the folder
   mkdir -p ~/Music/MinAmp-hold && mv "$M/$H" ~/Music/MinAmp-hold/
   ```

3. Wait for the `encoded` line, then sync.
4. Expected:
   - `$S` shows exactly 1 track fetched.
   - The watch shows "+1 -1" under **Sync now**.
   - The new song plays, and the song you moved out is gone.
5. Restore both:

   ```bash
   mv ~/Music/MinAmp-hold/"$H" "$M/" && rmdir ~/Music/MinAmp-hold
   ```

   Then delete the added song from `$M` and sync again. Expected: "+1 -1" the other way around.

## 3. A 30-song playlist, with battery

1. Copy 30 songs into a hidden folder. The server ignores folders that start with a dot until you rename them.

   ```bash
   mkdir "$M/.Test30" && cd "$T" && ls -1 | head -30 | while IFS= read -r f; do cp -p "$f" "$M/.Test30/"; done
   ls "$M/.Test30" | wc -l      # should print 30
   ```

2. Battery: charge the watch to at least 80%, unplug it and leave it for 10 minutes. Note the battery percentage and the time. Use the same place to read it before and after: the watch's controls menu or Garmin Connect.
3. Make the folder visible and wait for 30 `encoded` lines, about 4 minutes:

   ```bash
   mv "$M/.Test30" "$M/Test30"
   ```

4. Sync.
5. Expected:
   - `$S` shows 30 tracks fetched, 0 failed, and the report returned 200.
   - The watch shows "Test30" with 30 tracks.
   - A few songs play, including the last one.
6. Note the battery percentage right after the sync, and how long the sync took (from `$S`).
7. Baseline: leave the watch idle for the same length of time and note the drop. Battery use for the sync is the sync's drop minus the idle drop.
8. Readings only show whole percents. For a second reading, hide the folder (`mv "$M/Test30" "$M/.Test30"`), sync, show it again and sync again.

Estimate: 30 songs at about 2.7 MB each is about 80 MB, which takes roughly 7–8 minutes at the speeds seen so far.

## 4. Sync with nothing changed

1. Sync again right away.
2. Expected: `$S` shows 0 tracks fetched. The watch shows "+0 -0".

## 5. Five songs for the failure tests

Copy 5 more songs into a hidden folder:

```bash
mkdir "$M/.Test5" && cd "$T" && ls -1 | sed -n 31,35p | while IFS= read -r f; do cp -p "$f" "$M/.Test5/"; done
```

- To give a test songs to download, make the folder visible: `mv "$M/.Test5" "$M/Test5"`.
- To remove them from the watch afterwards, hide the folder again (`mv "$M/Test5" "$M/.Test5"`) and sync.

## 6. Wrong token

The token is changed on the server, so the watch needs no reinstall.

1. Back up the secrets file and give the server a new token:

   ```bash
   cp -p ~/.config/minamp/secrets.env ~/.config/minamp/secrets.env.bak
   sed -i '' "s/^MINAMP_TOKEN=.*/MINAMP_TOKEN=$(openssl rand -hex 32)/" ~/.config/minamp/secrets.env
   launchctl kickstart -k gui/$(id -u)/local.minamp.server
   ```

2. Sync 6 times.
3. Expected:
   - Syncs 1–5 show "Wrong token".
   - Sync 6 shows "Too many wrong tokens; wait 10 minutes".
   - `$L` has a single 401 per sync, with no report after it.
   - Nothing on the watch changes.
4. Read the message under **Sync now** in the app. The system's sync screen may not show it.
5. Restore. The restart also clears the block.

   ```bash
   mv ~/.config/minamp/secrets.env.bak ~/.config/minamp/secrets.env
   launchctl kickstart -k gui/$(id -u)/local.minamp.server
   ```

   Don't run `watch/build.sh` while the wrong token is in place.

## 7. Server off

1. Stop only the music server, then sync:

   ```bash
   launchctl bootout gui/$(id -u)/local.minamp.server
   ```

   Expected: "Server not running (502)".
2. Stop Caddy too, then sync:

   ```bash
   launchctl bootout gui/$(id -u)/local.minamp.caddy
   ```

   Expected: "Server unreachable (code)". Note the code.
3. Restore both:

   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.minamp.caddy.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.minamp.server.plist
   ```

   The last line of `$L` should read "started on".

## 8. Server stops mid-download

1. Make Test5 visible, wait for 5 `encoded` lines, start a sync and watch `tail -f $L`.
2. After the first track line appears, stop the server:

   ```bash
   launchctl kill SIGTERM gui/$(id -u)/local.minamp.server
   ```

   launchd restarts it after about 10 seconds.
3. Expected: one of two outcomes.
   - The retry succeeds after the restart, and all 5 songs arrive.
   - The sync stops with "Connection lost; sync again (502)".
4. Sync again. Expected: only the missing songs transfer, and all 5 play.

## 9. Wi-Fi drop mid-download

1. Hide Test5 and sync, so its songs are removed from the watch. Then make it visible again.
2. Start a sync. After the first track line, cut the connection:
   - walk the watch out of Wi-Fi range for 2–3 minutes, or
   - turn the Mac's Wi-Fi off for 2 minutes. That also interrupts anything else on the Mac that uses the network.
3. Expected:
   - The sync stops with "Connection lost; sync again (code)" after one retry. It doesn't try every remaining song.
   - Note how long it took, and the code.
4. Sync again. Expected: only the missing songs transfer, and all 5 play.

## 10. Same song in two playlists

A song's ID comes from the file's contents, so the same file in two playlist folders should be stored on the watch once.

1. Copy one song that's already on the watch into a second picked playlist folder (create one if needed, and turn it on in the menu bar app).
2. Wait for the server to list it, then sync.
3. Expected:
   - `$S` shows 0 tracks fetched.
   - The song shows in both playlists on the watch, and plays from each.
4. Delete the copy from the second folder and sync. Expected: the song is still in the first playlist and plays.

Copies with different bytes (one copy's tags edited, or a copy from another source) get their own ID, so they are stored twice.

## 11. Clean up

1. Move Test30 and Test5 (visible or hidden) to the Trash, then sync. Expected: "-35".
2. Check that both services are running:

   ```bash
   launchctl print gui/$(id -u)/local.minamp.server | grep -E "state|pid"
   ```

3. Check that `~/.config/minamp/secrets.env.bak` is gone.

## Results

| Test | Expected | Result |
| --- | --- | --- |
| 1 Simulator | Syncs and plays | |
| 2 Add one, remove one | 1 fetched, "+1 -1" | Pass, 19 Dec 2026: 1 fetched each way (2.2 MB in 3 s, 2.7 MB in 2.5 s); the menu now refreshes after a sync |
| 3 30 songs | 30 fetched, 0 failed | Pass, 19 Dec 2026: 30 fetched (86.8 MB), 0 failed, report 200 |
| 3 Time and battery for 30 songs | about 8 min; battery to be measured | 6.3 min at 0.38 MB/s; battery 96% to 95% (1%, idle baseline not taken) |
| 4 Nothing changed | 0 fetched | Pass, 19 Dec 2026: 0 fetched, "+0 -0" |
| 6 Wrong token | "Wrong token", then the block after 5 | Pass, 19 Dec 2026: 5 × 401, then 429; one request per sync, no reports |
| 7 Server off | "Server not running", then "Server unreachable" | Pass, 19 Dec 2026: "Server not running (502)", then "Server unreachable (0)"; 0 is the watch's UNKNOWN_ERROR for a refused connection |
| 8 Server stops mid-download | Retried or "Connection lost"; next sync fetches only the missing songs | Pass, 19 Dec 2026: server down 40 s during song 3, "Connection lost; sync again (502)" after 2 songs; next sync fetched the other 3, "+3 -0". A plain kill is restarted by launchd in under a second, too fast to notice |
| 9 Wi-Fi drop | "Connection lost" after one retry; next sync fetches only the missing songs | Skipped, 19 Dec 2026; test 8 covers the same stop-and-resume path |
| 10 Same song in two playlists | 0 fetched; plays from both | |
