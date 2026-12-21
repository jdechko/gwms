import Toybox.Application;
import Toybox.Communications;
import Toybox.Graphics;
import Toybox.Lang;
import Toybox.Media;
import Toybox.PersistedContent;
import Toybox.System;
import Toybox.Time;
import Toybox.Time.Gregorian;
import Toybox.WatchUi;

// Keeps this much of the music storage free.
const STORAGE_MARGIN = 20 * 1024 * 1024;
// Cover art is fetched at this size (pixels, square). Storage keeps values up to 32 KB.
const ART_SIZE = 120;
// Off: the watch sends image downloads through Garmin's servers, which can't reach a home
// server, so every cover fails with 404. See NOTES.md for the planned workaround.
const ART_ENABLED = false;

// One sync: read the playlists, delete tracks no longer listed, download new ones
// (each retried once), then report what is on the watch to the server.
// Every step is saved as it happens, so a cancelled or failed sync keeps its progress
// and the next sync only fetches what is still missing.
class MinAmpSync extends Communications.SyncDelegate {

    private var _base as String = "";
    private var _headers as Dictionary = {};
    private var _token as String = "";
    private var _lists as Array<Dictionary> = [] as Array<Dictionary>;    // selected playlists from the server
    private var _listIdx as Number = 0;
    private var _listIds as Array<String> = [] as Array<String>;        // track IDs of the playlist being read
    private var _wanted as Array<String> = [] as Array<String>;         // track IDs in play order, no repeats
    private var _info as Dictionary<String, Array> = {} as Dictionary<String, Array>; // id -> [title, artist, album, bytes, format, art]
    private var _queue as Array<String> = [] as Array<String>;
    private var _qIdx as Number = 0;
    private var _retried as Boolean = false;
    private var _added as Number = 0;
    private var _removed as Number = 0;
    private var _skipped as Number = 0;
    private var _failed as Number = 0;
    private var _totalBytes as Long = 0l;
    private var _doneBytes as Long = 0l;
    private var _finished as Boolean = false;
    private var _artQueue as Array<Array> = [] as Array<Array>;        // [art ID, a track ID with that cover]
    private var _artIdx as Number = 0;
    private var _error as String? = null;
    private var _encoding as Number = 0;            // songs the server hasn't listed yet (still encoding)
    private var _version as String? = null;         // listing version of the playlist being read
    private var _restarts as Number = 0;
    // The tracks on the watch, kept in memory once planned so large libraries don't read the
    // stored list for every song. _haveSet is for lookups; null until plan() runs.
    private var _have as Array<String> = [] as Array<String>;
    private var _haveSet as Dictionary<String, Boolean>? = null;
    private var _haveDirty as Boolean = false;
    private var _sinceSave as Number = 0;
    const HAVE_SAVE_EVERY = 10;

    function initialize() {
        SyncDelegate.initialize();
    }

    function isSyncNeeded() as Boolean {
        return true;
    }

    function onStartSync() as Void {
        log("sync start");
        _base = Store.serverUrl();
        var token = Store.setting("token");
        if (_base.equals("") || token.equals("")) {
            finish("Set an HTTPS server URL and token", false);
            return;
        }
        _token = token;
        _headers = {"Authorization" => "Bearer " + token};
        getJson("/v1/playlists", method(:onPlaylists));
    }

    // The system may call this on a new delegate after the sync ended; progress is already saved.
    function onStopSync() as Void {
        log("sync stopped");
        _finished = true;
        flushHave();
        Communications.cancelAllRequests();
        Communications.notifySyncComplete(null);
    }

    // --- playlists ---------------------------------------------------------
    // Response callbacks take two arguments: the watch passes a third only when the request sets :context.

    function onPlaylists(code as Number, data as Null or Dictionary or String or ByteArray or PersistedContent.Iterator) as Void {
        if (_finished) { return; }
        if (code != 200 || !(data instanceof Dictionary)) {
            finish(describe(code), canReport(code));
            return;
        }
        var all = (data as Dictionary)["playlists"] as Array<Dictionary>;
        var enc = (data as Dictionary)["encoding"];
        _encoding = enc instanceof Number ? enc : 0;
        var wanted = Store.wantedPlaylists();
        _lists = [] as Array<Dictionary>;
        for (var i = 0; i < all.size(); i++) {
            var name = all[i]["name"] as String;
            if (wanted.size() == 0 || wanted.indexOf(name.toLower()) >= 0) {
                _lists.add(all[i]);
            }
        }
        if (_lists.size() == 0) {
            finish(wanted.size() > 0 ? "No playlist with that name on the server" : "No music on the server", true);
            return;
        }
        getPage(0);
    }

    // The watch can't take a large reply, so each playlist comes in pages.
    const PAGE = 20;

    private function getPage(offset as Number) as Void {
        getJson("/v1/playlists/" + _lists[_listIdx]["id"] + "?limit=" + PAGE + "&offset=" + offset,
                method(:onPlaylist));
    }

    function onPlaylist(code as Number, data as Null or Dictionary or String or ByteArray or PersistedContent.Iterator) as Void {
        if (_finished) { return; }
        if (code != 200 || !(data instanceof Dictionary)) {
            finish(describe(code), canReport(code));
            return;
        }
        var pid = _lists[_listIdx]["id"] as String;
        // A playlist that changes between pages would skip or repeat tracks: read everything again.
        var version = (data as Dictionary)["version"];
        if (_version != null && version instanceof String && !version.equals(_version)) {
            _restarts++;
            if (_restarts > 3) {
                finish("Music changed during the sync; sync again", true);
                return;
            }
            log("listing changed, rereading");
            _lists = [] as Array<Dictionary>;
            _listIdx = 0;
            _listIds = [] as Array<String>;
            _wanted = [] as Array<String>;
            _info = {} as Dictionary<String, Array>;
            _version = null;
            getJson("/v1/playlists", method(:onPlaylists));
            return;
        }
        _version = version instanceof String ? version : null;
        var tracks = (data as Dictionary)["tracks"] as Array<Dictionary>;
        var ids = _listIds;
        for (var i = 0; i < tracks.size(); i++) {
            var t = tracks[i];
            var id = t["id"] as String;
            ids.add(id);
            if (!_info.hasKey(id)) {
                _info[id] = [t["title"], t["artist"], t["album"], t["bytes"], t["format"], t["art"]];
                _wanted.add(id);
            }
        }
        var next = (data as Dictionary)["next"];
        if (next instanceof Number) {
            getPage(next);
            return;
        }
        if (!save("p:" + pid, ids)) { return; }
        _listIds = [] as Array<String>;
        _version = null;
        _listIdx++;
        if (_listIdx < _lists.size()) {
            getPage(0);
        } else {
            plan();
        }
    }

    // --- plan: save playlists, delete removed tracks, queue new ones ---------

    private function plan() as Void {
        var old = Store.playlists();
        var pls = [] as Array<Array>;
        var idSet = {} as Dictionary<String, Boolean>;
        for (var i = 0; i < _lists.size(); i++) {
            var pid = _lists[i]["id"] as String;
            pls.add([pid, _lists[i]["name"]]);
            idSet[pid] = true;
        }
        for (var i = 0; i < old.size(); i++) {
            if (!idSet.hasKey(old[i][0] as String)) { Application.Storage.deleteValue("p:" + old[i][0]); }
        }
        if (!save("pls", pls)) { return; }

        var have = Store.have();
        var keep = [] as Array<String>;
        for (var i = 0; i < have.size(); i++) {
            var id = have[i];
            if (_info.hasKey(id) || _encoding > 0) {
                // While the Mac is still encoding, a song missing from the list may only be
                // waiting for its copy, so nothing is deleted until a later sync.
                keep.add(id);
            } else {
                deleteTrack(id);
                _removed++;
            }
        }
        keep = reconcile(keep);
        _have = keep;
        _haveSet = {} as Dictionary<String, Boolean>;
        for (var i = 0; i < keep.size(); i++) { (_haveSet as Dictionary)[keep[i]] = true; }
        if (!save("have", keep)) { return; }

        var stats = Media.getCacheStatistics();
        // Byte counts stay Long: the watch's capacity is well past a Number's 2 GB limit.
        var free = stats.capacity - stats.size - STORAGE_MARGIN;
        for (var i = 0; i < _wanted.size(); i++) {
            var id = _wanted[i];
            if ((_haveSet as Dictionary).hasKey(id)) { continue; }
            var bytes = _info[id][3] as Number;
            if (_totalBytes + bytes.toLong() <= free) {
                _queue.add(id);
                _totalBytes += bytes;
            } else {
                _skipped++;
            }
        }
        log("plan: " + _queue.size() + " to download, " + _removed + " removed, " + _skipped + " skipped, free " + free +
            (_encoding > 0 ? ", " + _encoding + " still encoding" : ""));
        downloadNext();
    }

    // Matches the records against the watch's media cache. Deletes downloads with no record
    // (a sync stopped between a download finishing and its record being saved), and drops
    // records whose file is gone, so those tracks download again. Returns the tracks kept.
    private function reconcile(keep as Array<String>) as Array<String> {
        var cached = {} as Dictionary<Number, Boolean>;
        var it = Media.getContentRefIter({:contentType => Media.CONTENT_TYPE_AUDIO});
        var ref = it != null ? it.next() : null;
        while (ref != null) {
            cached[ref.getId() as Number] = false;      // false: no record yet
            ref = it.next();
        }
        // An empty cache with records on file most likely means this firmware's iterator lists
        // nothing; trust the records rather than download everything again.
        if (cached.size() == 0 && keep.size() > 0) {
            log("reconcile: cache lists nothing, keeping " + keep.size() + " records");
            return keep;
        }
        var out = [] as Array<String>;
        for (var i = 0; i < keep.size(); i++) {
            var t = Store.track(keep[i]);
            if (t != null && cached.hasKey(t[0] as Number)) {
                cached[t[0] as Number] = true;
                out.add(keep[i]);
            } else {
                deleteTrack(keep[i]);
            }
        }
        var refs = cached.keys();
        var orphans = 0;
        for (var i = 0; i < refs.size(); i++) {
            if (cached[refs[i]] == false) {
                orphans++;
                try {
                    Media.deleteCachedItem(new Media.ContentRef(refs[i] as Number, Media.CONTENT_TYPE_AUDIO));
                } catch (e) {
                    log("orphan delete failed");
                }
            }
        }
        log("reconcile: " + refs.size() + " cached, " + orphans + " orphans, " + (keep.size() - out.size()) + " missing");
        return out;
    }

    private function deleteTrack(id as String) as Void {
        var t = Store.track(id);
        if (t != null) {
            Application.Storage.deleteValue("r:" + t[0]);
            try {
                Media.deleteCachedItem(new Media.ContentRef(t[0] as Number, Media.CONTENT_TYPE_AUDIO));
            } catch (e) {
                log("delete failed for " + id);
            }
        }
        Application.Storage.deleteValue("t:" + id);
    }

    // --- downloads ------------------------------------------------------------

    private function downloadNext() as Void {
        if (_qIdx >= _queue.size()) {
            flushHave();
            if (ART_ENABLED) {
                startArt();
            } else {
                finish(summary(), true);
            }
            return;
        }
        var id = _queue[_qIdx];
        var format = _info[id][4] as String;
        Communications.makeWebRequest(_base + "/v1/tracks/" + id, null, {
            :method => Communications.HTTP_REQUEST_METHOD_GET,
            :headers => _headers,
            :responseType => Communications.HTTP_RESPONSE_CONTENT_TYPE_AUDIO,
            :mediaEncoding => format.equals("mp3") ? Media.ENCODING_MP3 : Media.ENCODING_M4A
        }, method(:onTrack));
    }

    function onTrack(code as Number, data as Null or Dictionary or String or ByteArray or PersistedContent.Iterator) as Void {
        if (_finished) { return; }
        var id = _queue[_qIdx];
        var obj = data as Object?;
        if (code == 200 && obj instanceof Media.ContentRef) {
            var info = _info[id];
            // Keep the ref ID exactly as returned (a Number); a text copy does not match the cache.
            if (!save("t:" + id, [(obj as Media.ContentRef).getId(), info[0], info[1], info[2]])) { return; }
            _have.add(id);
            (_haveSet as Dictionary)[id] = true;
            _haveDirty = true;
            _sinceSave++;
            if (_sinceSave >= HAVE_SAVE_EVERY) {
                if (!save("have", _have)) { return; }
                _haveDirty = false;
                _sinceSave = 0;
            }
            _added++;
        } else if (code == 401 || code == 429) {
            finish(describe(code), false);
            return;
        } else if (code == Communications.REQUEST_CANCELLED) {
            // Cancelled (onStopSync ran): stop quietly; progress is already saved.
            log("track " + id + " cancelled");
            flushHave();
            _finished = true;
            return;
        } else if (code == Communications.STORAGE_FULL) {
            _skipped += _queue.size() - _qIdx;
            finish(summary(), true);
            return;
        } else if (_retried && lostConnection(code)) {
            // Lost the network or the server twice in a row: stop instead of timing out on every track.
            finish("Connection lost; sync again (" + code + ")", false);
            return;
        } else if (!_retried) {
            log("track " + id + " failed with " + code + ", retrying");
            _retried = true;
            downloadNext();
            return;
        } else {
            log("track " + id + " failed with " + code);
            _failed++;
        }
        _retried = false;
        _doneBytes += _info[id][3] as Number;
        _qIdx++;
        if (_totalBytes > 0) {
            Communications.notifySyncProgress(((_doneBytes * 100) / _totalBytes).toNumber());
        }
        downloadNext();
    }

    // --- cover art -------------------------------------------------------------
    // Each distinct cover is fetched once and kept as "a:<art ID>"; "r:<content ref>" maps a
    // track to its cover for the player. Art problems never fail the sync.

    private function startArt() as Void {
        var have = Store.have();
        var needed = [] as Array<String>;
        var neededSet = {} as Dictionary<String, Boolean>;
        for (var i = 0; i < have.size(); i++) {
            var id = have[i];
            var t = Store.track(id);
            var art = _info.hasKey(id) ? _info[id][5] : null;
            if (t == null || !(art instanceof String) || (art as String).equals("")) { continue; }
            var artStr = art as String;
            Application.Storage.setValue("r:" + t[0], artStr);
            if (!neededSet.hasKey(artStr)) {
                neededSet[artStr] = true;
                needed.add(artStr);
                if (Application.Storage.getValue("a:" + artStr) == null) { _artQueue.add([artStr, id]); }
            }
        }
        var stored = Application.Storage.getValue("arts");
        var old = stored != null ? stored as Array<String> : [] as Array<String>;
        for (var i = 0; i < old.size(); i++) {
            if (!neededSet.hasKey(old[i])) { Application.Storage.deleteValue("a:" + old[i]); }
        }
        save("arts", needed);
        log("art: " + _artQueue.size() + " to fetch");
        nextArt();
    }

    private function nextArt() as Void {
        if (_artIdx >= _artQueue.size()) {
            finish(summary(), true);
            return;
        }
        Communications.makeImageRequest(_base + "/v1/tracks/" + _artQueue[_artIdx][1] + "/art",
            {"size" => ART_SIZE, "token" => _token},
            {:maxWidth => ART_SIZE, :maxHeight => ART_SIZE},
            method(:onArt));
    }

    function onArt(code as Number, data as WatchUi.BitmapResource or Graphics.BitmapReference or Null) as Void {
        if (_finished) { return; }
        var art = _artQueue[_artIdx][0] as String;
        if (code == 200 && data != null) {
            try {
                Application.Storage.setValue("a:" + art, data as WatchUi.BitmapResource or Graphics.BitmapReference);
            } catch (e) {
                log("art " + art + " too large to keep");
            }
        } else {
            log("art " + art + " failed with " + code);
        }
        _artIdx++;
        nextArt();
    }

    // --- finish: save the result, report to the server, tell the system -------

    private function flushHave() as Void {
        if (_haveDirty) {
            try {
                Application.Storage.setValue("have", _have);
            } catch (e) {
                log("save have failed: " + e.getErrorMessage());
            }
            _haveDirty = false;
            _sinceSave = 0;
        }
    }

    // `report` is false when the server cannot be reached, so no report is attempted.
    private function finish(error as String?, report as Boolean) as Void {
        if (_finished) { return; }
        _finished = true;
        flushHave();
        _error = error;
        var now = Gregorian.info(Time.now(), Time.FORMAT_SHORT);
        try {
            Application.Storage.setValue("last", {
                "at" => now.month + "/" + now.day + " " + now.hour.format("%02d") + ":" + now.min.format("%02d"),
                "error" => error,
                "added" => _added, "removed" => _removed, "skipped" => _skipped, "failed" => _failed
            });
        } catch (e) {
            log("save last failed: " + e.getErrorMessage());
        }
        log("sync done: " + (error != null ? error : "ok") + ", +" + _added + " -" + _removed);
        if (!report) {
            Communications.notifySyncComplete(error);
            return;
        }
        _parts = stateParts();
        _part = 0;
        sendPart();
    }

    // The watch cuts a request body off at about 2 KB, so the report goes in parts of up to
    // REPORT_IDS track IDs (about 1.3 KB each), which the server joins.
    const REPORT_IDS = 60;
    private var _parts as Array<Dictionary> = [] as Array<Dictionary>;
    private var _part as Number = 0;

    private function sendPart() as Void {
        var body = _parts[_part];
        body["part"] = _part;
        body["parts"] = _parts.size();
        Communications.makeWebRequest(_base + "/v1/watch/state", body, {
            :method => Communications.HTTP_REQUEST_METHOD_POST,
            :headers => {
                "Authorization" => _headers["Authorization"],
                "Content-Type" => Communications.REQUEST_CONTENT_TYPE_JSON
            },
            :responseType => Communications.HTTP_RESPONSE_CONTENT_TYPE_JSON
        }, method(:onReported));
    }

    function onReported(code as Number, data as Null or Dictionary or String or ByteArray or PersistedContent.Iterator) as Void {
        log("state report " + (_part + 1) + "/" + _parts.size() + ": " + code);
        _part++;
        if (code == 200 && _part < _parts.size()) {
            sendPart();
            return;
        }
        Communications.notifySyncComplete(_error);
    }

    // The report split into parts. A playlist's IDs may run across parts; every playlist appears
    // in at least one part, so empty ones are reported too.
    private function stateParts() as Array<Dictionary> {
        var all = stateBody();
        var lists = all["playlists"] as Dictionary<String, Array<String>>;
        var parts = [] as Array<Dictionary>;
        var cur = {} as Dictionary<String, Array<String>>;
        var count = 0;
        var keys = lists.keys();
        for (var i = 0; i < keys.size(); i++) {
            if (count >= REPORT_IDS && cur.size() > 0) {
                parts.add(cur);
                cur = {} as Dictionary<String, Array<String>>;
                count = 0;
            }
            var ids = lists[keys[i]] as Array<String>;
            cur[keys[i]] = [] as Array<String>;
            count++;
            for (var j = 0; j < ids.size(); j++) {
                if (count >= REPORT_IDS) {
                    parts.add(cur);
                    cur = {keys[i] => [] as Array<String>} as Dictionary<String, Array<String>>;
                    count = 1;
                }
                (cur[keys[i]] as Array<String>).add(ids[j]);
                count++;
            }
        }
        parts.add(cur);
        var out = [] as Array<Dictionary>;
        for (var i = 0; i < parts.size(); i++) {
            var body = {} as Dictionary;
            var k = all.keys();
            for (var j = 0; j < k.size(); j++) { body[k[j]] = all[k[j]]; }
            body["playlists"] = parts[i];
            out.add(body);
        }
        return out;
    }

    // {playlists: {id: [track IDs on the watch]}, syncedAt, result, added, removed, skipped, failed}
    private function stateBody() as Dictionary {
        var lists = {} as Dictionary<String, Array<String>>;
        var pls = Store.playlists();
        for (var i = 0; i < pls.size(); i++) {
            var ids = Store.playlistTracks(pls[i][0] as String);
            var on = [] as Array<String>;
            for (var j = 0; j < ids.size(); j++) {
                var on_watch = _haveSet != null ? (_haveSet as Dictionary).hasKey(ids[j]) : Store.track(ids[j]) != null;
                if (on_watch) { on.add(ids[j]); }
            }
            lists[pls[i][0] as String] = on;
        }
        var u = Gregorian.utcInfo(Time.now(), Time.FORMAT_SHORT);
        return {
            "playlists" => lists,
            "syncedAt" => u.year + "-" + u.month.format("%02d") + "-" + u.day.format("%02d") + "T" +
                u.hour.format("%02d") + ":" + u.min.format("%02d") + ":" + u.sec.format("%02d") + "Z",
            "result" => _error != null ? _error : "ok",
            "added" => _added, "removed" => _removed, "skipped" => _skipped, "failed" => _failed
        };
    }

    // --- helpers --------------------------------------------------------------

    private function getJson(path as String, callback as Method) as Void {
        Communications.makeWebRequest(_base + path, null, {
            :method => Communications.HTTP_REQUEST_METHOD_GET,
            :headers => _headers,
            :responseType => Communications.HTTP_RESPONSE_CONTENT_TYPE_JSON
        }, callback);
    }

    private function summary() as String? {
        if (_failed > 0) { return _failed + " tracks failed; sync again"; }
        if (_skipped > 0) { return "Storage full: " + _skipped + " tracks not copied"; }
        return null;
    }

    // False when a report can't succeed: no server, a bad token, or a block.
    private function canReport(code as Number) as Boolean {
        return code > 0 && code != 401 && code != 429 && code != 502 && code != 503 && code != 504;
    }

    private function lostConnection(code as Number) as Boolean {
        return code == Communications.NETWORK_REQUEST_TIMED_OUT || code == Communications.REQUEST_CONNECTION_DROPPED ||
            code == Communications.BLE_HOST_TIMEOUT || code == Communications.BLE_SERVER_TIMEOUT ||
            code == Communications.BLE_CONNECTION_UNAVAILABLE || code == 502 || code == 503 || code == 504;
    }

    private function describe(code as Number) as String {
        if (code == 401) { return "Wrong token"; }
        if (code == 502 || code == 503 || code == 504) { return "Server not running (" + code + ")"; }
        if (code == 429) { return "Too many wrong tokens; wait 10 minutes"; }
        if (code <= 0) { return "Server unreachable (" + code + ")"; }
        return "Server error " + code;
    }

    // A stored value is limited in size (about 32 KB, roughly 1,500 track IDs). Ends the sync
    // with a message instead of crashing when a list outgrows it.
    private function save(key as String, value as Array) as Boolean {
        try {
            Application.Storage.setValue(key, value);
            return true;
        } catch (e) {
            log("save " + key + " failed: " + e.getErrorMessage());
            finish("Too many songs for the watch to track", false);
            return false;
        }
    }

    private function log(msg as String) as Void {
        System.println("minamp: " + msg);
    }
}
