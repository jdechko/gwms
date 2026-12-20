import Toybox.Application;
import Toybox.Communications;
import Toybox.Lang;
import Toybox.Media;
import Toybox.System;
import Toybox.Timer;
import Toybox.WatchUi;

class MinAmpApp extends Application.AudioContentProviderApp {

    function initialize() {
        AudioContentProviderApp.initialize();
    }

    function getContentDelegate(arg as PersistableType) as Media.ContentDelegate {
        return new MinAmpContent();
    }

    function getSyncDelegate() as Communications.SyncDelegate? {
        return new MinAmpSync();
    }

    function getPlaybackConfigurationView() as [WatchUi.Views] or [WatchUi.Views, WatchUi.InputDelegates] {
        return [new MainMenu(), new MainMenuDelegate()];
    }

    function getSyncConfigurationView() as [WatchUi.Views] or [WatchUi.Views, WatchUi.InputDelegates] {
        return [new MainMenu(), new MainMenuDelegate()];
    }
}

// The app's one screen: playlists to play, then "Sync now" and the last sync's result.
// Rebuilt each time it is shown, so it is current when you come back from a sync.
// Left alone for IDLE_MS, it closes, so the watch goes back to the watch face.
class MainMenu extends WatchUi.Menu2 {

    const IDLE_MS = 120000;
    private var _idle as Timer.Timer?;

    function initialize() {
        Menu2.initialize({:title => "MinAmp"});
        fill();
    }

    function onShow() as Void {
        Menu2.onShow();
        while (getItem(0) != null) { deleteItem(0); }
        fill();
        if (_idle == null) { _idle = new Timer.Timer(); }
        (_idle as Timer.Timer).stop();
        (_idle as Timer.Timer).start(method(:onIdle), IDLE_MS, false);
        System.println("minamp: menu shown, idle timer started");
    }

    function onHide() as Void {
        if (_idle != null) { (_idle as Timer.Timer).stop(); }
        Menu2.onHide();
    }

    // System.exit() didn't close the menu on a Forerunner 965 (the music app keeps the provider
    // running), so the menu pops itself instead.
    function onIdle() as Void {
        System.println("minamp: menu idle, closing");
        WatchUi.popView(WatchUi.SLIDE_IMMEDIATE);
    }

    private function fill() as Void {
        var pls = Store.playlists();
        var playing = Store.playingId();
        for (var i = 0; i < pls.size(); i++) {
            var pid = pls[i][0] as String;
            var n = Store.downloadedCount(pid);
            var total = Store.playlistTracks(pid).size();
            var sub = n == total ? n + " tracks" : n + " of " + total + " tracks";
            if (pid.equals(playing) && pls.size() > 1) { sub += ", playing"; }
            addItem(new WatchUi.MenuItem(pls[i][1] as String, sub, pid, null));
        }
        addItem(new WatchUi.MenuItem("Sync now", lastSyncText(), :sync, null));
    }
}

function lastSyncText() as String {
    var last = Application.Storage.getValue("last") as Dictionary?;
    if (last == null) { return "Never synced"; }
    var err = last["error"];
    return last["at"] + ": " + (err != null ? err : "+" + last["added"] + " -" + last["removed"]);
}

class MainMenuDelegate extends WatchUi.Menu2InputDelegate {

    function initialize() {
        Menu2InputDelegate.initialize();
    }

    function onSelect(item as WatchUi.MenuItem) as Void {
        var id = item.getId();
        if (id == :sync) {
            Communications.startSync();
        } else if (id instanceof String) {
            System.println("minamp: play " + id + ", " + Store.downloadedCount(id) + " on watch");
            if (Store.downloadedCount(id) == 0) { return; }
            Application.Storage.setValue("playing", id);
            Media.startPlayback(null);
        }
    }
}
