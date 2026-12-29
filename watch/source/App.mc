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
        var menu = new MainMenu();
        return [menu, new MainMenuDelegate(menu)];
    }

    function getSyncConfigurationView() as [WatchUi.Views] or [WatchUi.Views, WatchUi.InputDelegates] {
        var menu = new MainMenu();
        return [menu, new MainMenuDelegate(menu)];
    }
}

// The app's one screen: playlists to play, then "Sync now" and the last sync's result.
// Rebuilt each time it is shown, so it is current when you come back from a sync.
// Left alone for IDLE_MS, it closes, so the watch goes back to the watch face.
class MainMenu extends WatchUi.Menu2 {

    const IDLE_MS = 30000;
    private var _idle as Timer.Timer?;

    function initialize() {
        Menu2.initialize({:title => "MinAmp"});
    }

    function onShow() as Void {
        Menu2.onShow();
        while (getItem(0) != null) { deleteItem(0); }
        fill();
        resetIdle();
        System.println("minamp: menu shown, idle timer started");
    }

    function onHide() as Void {
        if (_idle != null) { (_idle as Timer.Timer).stop(); }
        Menu2.onHide();
    }

    function resetIdle() as Void {
        if (_idle == null) { _idle = new Timer.Timer(); }
        (_idle as Timer.Timer).stop();
        (_idle as Timer.Timer).start(method(:onIdle), IDLE_MS, false);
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
        var haveMap = Store.haveSet();
        for (var i = 0; i < pls.size(); i++) {
            var pid = pls[i][0] as String;
            var n = Store.downloadedCountIn(pid, haveMap);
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

    private var _menu as MainMenu;

    function initialize(menu as MainMenu) {
        Menu2InputDelegate.initialize();
        _menu = menu;
    }

    function onWrap(key as WatchUi.Key) as Boolean {
        _menu.resetIdle();
        return true;
    }

    function onSelect(item as WatchUi.MenuItem) as Void {
        _menu.resetIdle();
        var id = item.getId();
        if (id == :sync) {
            Communications.startSync();
        } else if (id instanceof String) {
            var count = Store.downloadedCount(id);
            System.println("minamp: play " + id + ", " + count + " on watch");
            if (count == 0) { return; }
            Application.Storage.setValue("playing", id);
            Media.startPlayback(null);
        }
    }
}
