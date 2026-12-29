import Toybox.Application;
import Toybox.Lang;
import Toybox.Media;
import Toybox.System;

// Settings and everything the app keeps on the watch.
//
// Storage keys (Storage values are limited to 32 KB each, so tracks get one key apiece):
//   "have"        Array<String>  server track IDs that are downloaded
//   "t:<id>"      [ref, title, artist, album]  ref is the Media content ref ID (a Number)
//   "r:<ref>"     String  art ID of the track with that content ref
//   "a:<art ID>"  BitmapResource  cover art, one per distinct cover
//   "arts"        Array<String>  art IDs stored
//   "pls"         Array<[id, name]>  playlists from the last sync, in server order
//   "p:<id>"      Array<String>  a playlist's track IDs, in order
//   "playing"     String  playlist ID the player uses
//   "last"        Dictionary  result of the last sync, shown in the app
//   "shuffle", "repeat"  player modes
module Store {

    function setting(key as String) as String {
        var v = Application.Properties.getValue(key);
        return v instanceof String ? trim(v as String) : "";
    }

    // Server URL without a trailing slash. Requires HTTPS so the bearer token is never sent in cleartext.
    function serverUrl() as String {
        var url = setting("serverUrl");
        while (url.length() > 0 && (url.substring(url.length() - 1, null) as String).equals("/")) {
            url = url.substring(0, url.length() - 1) as String;
        }
        if (url.length() < 8 || !(url.substring(0, 8) as String).toLower().equals("https://")) {
            return "";
        }
        return url;
    }

    // Lower-case playlist names to sync; empty means all.
    function wantedPlaylists() as Array<String> {
        var out = [] as Array<String>;
        var parts = split(setting("playlists"), ",");
        for (var i = 0; i < parts.size(); i++) {
            var name = trim(parts[i]).toLower();
            if (name.length() > 0) { out.add(name); }
        }
        return out;
    }

    function have() as Array<String> {
        var v = Application.Storage.getValue("have");
        return v != null ? v as Array<String> : [] as Array<String>;
    }

    // Set of downloaded server track IDs from a single Storage read.
    function haveSet() as Dictionary<String, Boolean> {
        var ids = have();
        var set = {} as Dictionary<String, Boolean>;
        for (var i = 0; i < ids.size(); i++) {
            set[ids[i]] = true;
        }
        return set;
    }

    function track(id as String) as Array? {
        return Application.Storage.getValue("t:" + id) as Array?;
    }

    function playlists() as Array<Array> {
        var v = Application.Storage.getValue("pls");
        return v != null ? v as Array<Array> : [] as Array<Array>;
    }

    function playlistTracks(pid as String) as Array<String> {
        var v = Application.Storage.getValue("p:" + pid);
        return v != null ? v as Array<String> : [] as Array<String>;
    }

    // The playlist the player uses: the one picked in the app, else the first.
    function playingId() as String? {
        var pls = playlists();
        var chosen = Application.Storage.getValue("playing");
        for (var i = 0; i < pls.size(); i++) {
            if (pls[i][0].equals(chosen)) { return chosen as String; }
        }
        return pls.size() > 0 ? pls[0][0] as String : null;
    }

    // Number of a playlist's tracks that are on the watch, using a preloaded haveSet.
    function downloadedCountIn(pid as String, haveMap as Dictionary<String, Boolean>) as Number {
        var ids = playlistTracks(pid);
        var n = 0;
        for (var i = 0; i < ids.size(); i++) {
            if (haveMap.hasKey(ids[i])) { n++; }
        }
        return n;
    }

    // Number of a playlist's tracks that are on the watch.
    function downloadedCount(pid as String) as Number {
        return downloadedCountIn(pid, haveSet());
    }

    // The player's Content for a server track ID, with tags from the server.
    // The tags are a nicety: if anything about them fails, the track still plays as the watch has it.
    function content(id as String) as Media.Content? {
        var t = track(id);
        if (t == null) { return null; }
        var c = Media.getCachedContentObj(new Media.ContentRef(t[0] as Number, Media.CONTENT_TYPE_AUDIO));
        try {
            // Declared non-null, but the watch can return null for files it has no tags for.
            var meta = c.getMetadata() as Media.ContentMetadata?;
            if (meta == null) { meta = new Media.ContentMetadata(); }
            if (t[1] instanceof String && !(t[1] as String).equals("")) { meta.title = t[1] as String; }
            if (t[2] instanceof String && !(t[2] as String).equals("")) { meta.artist = t[2] as String; }
            if (t[3] instanceof String && !(t[3] as String).equals("")) { meta.album = t[3] as String; }
            c.setMetadata(meta);
        } catch (e) {
            System.println("minamp: tags not set for " + id);
        }
        return c;
    }

    function split(s as String, sep as String) as Array<String> {
        var out = [] as Array<String>;
        var rest = s;
        var at = rest.find(sep);
        while (at != null) {
            out.add(rest.substring(0, at) as String);
            rest = rest.substring(at + sep.length(), null) as String;
            at = rest.find(sep);
        }
        out.add(rest);
        return out;
    }

    function trim(s as String) as String {
        var chars = s.toCharArray();
        var a = 0;
        var b = chars.size();
        while (a < b && (chars[a] == ' ' || chars[a] == '\t' || chars[a] == '\n' || chars[a] == '\r')) { a++; }
        while (b > a && (chars[b - 1] == ' ' || chars[b - 1] == '\t' || chars[b - 1] == '\n' || chars[b - 1] == '\r')) { b--; }
        return s.substring(a, b) as String;
    }
}
