import Toybox.Application;
import Toybox.Lang;
import Toybox.Math;
import Toybox.Media;
import Toybox.System;
import Toybox.WatchUi;

// Asks the player once per launch to re-read the playback profile: it can keep
// the buttons from an earlier install otherwise.
var profileRefreshed as Boolean = false;

class MinAmpContent extends Media.ContentDelegate {

    private var _iterator as MinAmpIterator?;

    function initialize() {
        ContentDelegate.initialize();
    }

    function getContentIterator() as Media.ContentIterator? {
        if (_iterator == null) {
            _iterator = new MinAmpIterator();
        }
        return _iterator;
    }

    function resetContentIterator() as Media.ContentIterator? {
        _iterator = new MinAmpIterator();
        return _iterator;
    }

    // Shuffle button: toggles shuffle and keeps the current track playing.
    function onShuffle() as Void {
        var on = !(Application.Storage.getValue("shuffle") == true);
        Application.Storage.setValue("shuffle", on);
        (getContentIterator() as MinAmpIterator).setShuffle(on);
    }

    // Repeat button: off -> all -> one -> off.
    function onRepeat() as Void {
        var mode = Application.Storage.getValue("repeat");
        var next = Media.REPEAT_MODE_ALL;
        if (mode == Media.REPEAT_MODE_ALL) {
            next = Media.REPEAT_MODE_ONE;
        } else if (mode == Media.REPEAT_MODE_ONE) {
            next = Media.REPEAT_MODE_OFF;
        }
        Application.Storage.setValue("repeat", next);
    }

    function onAdAction(adContext as Object) as Void {}
    function onThumbsUp(contentRefId as Object) as Void {}
    function onThumbsDown(contentRefId as Object) as Void {}

    function onSong(contentRefId as Object, songEvent as Media.SongEvent, playbackPosition as Number or Media.PlaybackPosition) as Void {
        if (songEvent != Media.SONG_EVENT_START) { return; }
        if (!$.profileRefreshed) {
            $.profileRefreshed = true;
            Media.requestPlaybackProfileUpdate();
        }
        // Cover art saved during sync; null shows the player's default.
        var art = Application.Storage.getValue("r:" + contentRefId);
        var bmp = art != null ? Application.Storage.getValue("a:" + art) : null;
        Media.setAlbumArt(bmp instanceof WatchUi.BitmapResource ? bmp as WatchUi.BitmapResource : null);
    }
}

// Plays the chosen playlist in order or shuffled, with repeat off, all or one.
// _order holds indices into _songs; _pos is the position in _order.
class MinAmpIterator extends Media.ContentIterator {

    private var _songs as Array<String> = [] as Array<String>;   // server track IDs on the watch
    private var _order as Array<Number> = [] as Array<Number>;
    private var _pos as Number = 0;

    function initialize() {
        ContentIterator.initialize();
        var pid = Store.playingId();
        if (pid != null) {
            var ids = Store.playlistTracks(pid);
            for (var i = 0; i < ids.size(); i++) {
                if (Store.track(ids[i]) != null) { _songs.add(ids[i]); }
            }
        }
        buildOrder(shuffling(), -1);
        System.println("minamp: player opens " + pid + " with " + _songs.size() + " tracks");
    }

    // Rebuilds the play order and keeps track index `keep` (if >= 0) as the current one.
    private function buildOrder(shuffle as Boolean, keep as Number) as Void {
        _order = [] as Array<Number>;
        for (var i = 0; i < _songs.size(); i++) {
            _order.add(i);
        }
        if (shuffle) {
            for (var i = _order.size() - 1; i > 0; i--) {
                var j = (Math.rand() % (i + 1)).abs();
                var t = _order[i];
                _order[i] = _order[j];
                _order[j] = t;
            }
        }
        _pos = 0;
        if (keep >= 0) {
            var at = _order.indexOf(keep);
            if (shuffle && at > 0) {
                // Move the current track to the front so the rest plays shuffled after it.
                _order[at] = _order[0];
                _order[0] = keep;
            } else if (!shuffle) {
                _pos = keep;
            }
        }
    }

    function setShuffle(on as Boolean) as Void {
        buildOrder(on, _order.size() > 0 ? _order[_pos] : -1);
    }

    private function repeat() as Number {
        var mode = Application.Storage.getValue("repeat");
        return mode != null ? mode as Number : Media.REPEAT_MODE_OFF;
    }

    // Position one step (+1 or -1) from `pos`, or -1 past either end with repeat off.
    private function stepFrom(pos as Number, delta as Number) as Number {
        var n = _order.size();
        if (n == 0) { return -1; }
        if (repeat() == Media.REPEAT_MODE_ONE) { return pos; }
        var p = pos + delta;
        if (p >= 0 && p < n) { return p; }
        if (repeat() == Media.REPEAT_MODE_ALL) { return (p + n) % n; }
        return -1;
    }

    private function contentAtPos(p as Number) as Media.Content? {
        if (p < 0 || p >= _order.size()) {
            return null;
        }
        System.println("minamp: player loads " + _songs[_order[p]]);
        return Store.content(_songs[_order[p]]);
    }

    function canSkip() as Boolean { return true; }
    function get() as Media.Content? { return contentAtPos(_pos); }
    function peekNext() as Media.Content? { return contentAtPos(stepFrom(_pos, 1)); }
    function peekPrevious() as Media.Content? { return contentAtPos(stepFrom(_pos, -1)); }
    function shuffling() as Boolean { return Application.Storage.getValue("shuffle") == true; }
    function repeatMode() as Media.RepeatMode? { return repeat() as Media.RepeatMode; }

    function next() as Media.Content? {
        var p = stepFrom(_pos, 1);
        if (p < 0) { return null; }
        _pos = p;
        return get();
    }

    function previous() as Media.Content? {
        var p = stepFrom(_pos, -1);
        if (p < 0) { return null; }
        _pos = p;
        return get();
    }

    function getPlaybackProfile() as Media.PlaybackProfile? {
        var profile = new Media.PlaybackProfile();
        profile.attemptSkipAfterThumbsDown = false;
        // The player always shows its own play/pause; listing PLAYBACK adds a second one.
        // The rest fill its main screen in list order (two slots on the 965), then its menu.
        profile.playbackControls = [
            Media.PLAYBACK_CONTROL_NEXT,       // next track (SKIP_FORWARD is "forward 30 s")
            Media.PLAYBACK_CONTROL_PREVIOUS,   // previous track (SKIP_BACKWARD is "back 30 s")
            Media.PLAYBACK_CONTROL_SHUFFLE,
            Media.PLAYBACK_CONTROL_REPEAT
        ];
        profile.playbackNotificationThreshold = 1;
        profile.requirePlaybackNotification = false;
        profile.skipPreviousThreshold = 5;
        return profile;
    }
}
