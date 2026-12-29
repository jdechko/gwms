"""The playlists setting, server.toml editing and the per-song table behind the menu bar app."""
import json
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from minamp import config as config_mod
from minamp import ctl
from minamp.library import Library, MAIN_PLAYLIST_ID, playlist_id

FIXTURES = Path(__file__).parent / "fixtures"


class PickedPlaylistsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "MinAmp"
        for name in ("Workout", "Chill", "Old"):
            (self.root / name).mkdir(parents=True)
            shutil.copy(FIXTURES / "one.mp3", self.root / name / "one.mp3")
        shutil.copy(FIXTURES / "two.m4a", self.root / "two.m4a")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def names(self, picked):
        lib = Library(self.root, self.tmp / "cache", playlists=picked)
        return sorted(p["name"] for p in lib.playlists())

    def test_no_list_offers_every_folder(self):
        self.assertEqual(self.names(None), ["Chill", "MinAmp", "Old", "Workout"])

    def test_list_offers_only_picked_folders(self):
        self.assertEqual(self.names(["workout", "Chill"]), ["Chill", "Workout"])

    def test_main_folder_picked_by_its_name(self):
        self.assertEqual(self.names(["MinAmp"]), ["MinAmp"])

    def test_empty_list_offers_nothing(self):
        self.assertEqual(self.names([]), [])

    def test_config_reads_list(self):
        p = self.tmp / "server.toml"
        p.write_text('playlists = ["Workout"]\n')
        self.assertEqual(config_mod.load(p, require_token=False).playlists, ["Workout"])
        p.write_text('playlists = "Workout"\n')
        with self.assertRaises(config_mod.ConfigError):
            config_mod.load(p, require_token=False)


class TomlEditTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "server.toml"
        self.path.write_text('# my notes\nmusic_root = "~/Music/MinAmp"\n# encode = "flame:64"\nport = 8765\n')

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_replaces_key_and_keeps_comments(self):
        ctl.set_toml(self.path, "music_root", "~/Music/Other")
        text = self.path.read_text()
        self.assertIn("# my notes", text)
        self.assertIn('# encode = "flame:64"', text)
        self.assertEqual(tomllib.loads(text)["music_root"], "~/Music/Other")

    def test_adds_list_and_removes_it(self):
        ctl.set_toml(self.path, "playlists", ["Workout", 'Rock "n" Roll'])
        self.assertEqual(tomllib.loads(self.path.read_text())["playlists"], ["Workout", 'Rock "n" Roll'])
        ctl.set_toml(self.path, "playlists", None)
        self.assertNotIn("playlists", tomllib.loads(self.path.read_text()))

    def test_commented_key_is_not_replaced(self):
        ctl.set_toml(self.path, "encode", "lame-vbr:7")
        data = tomllib.loads(self.path.read_text())
        self.assertEqual(data["encode"], "lame-vbr:7")
        self.assertIn('# encode = "flame:64"', self.path.read_text())

    def test_set_playlists_creates_folders(self):
        root = self.tmp / "Music"
        root.mkdir()
        ctl.set_toml(self.path, "music_root", str(root))
        ctl.set_playlists(self.path, ["Workout", "Music"], offer_all=False)
        self.assertTrue((root / "Workout").is_dir())
        self.assertFalse((root / "Music").exists())     # the music folder's own name: its loose files
        with self.assertRaises(ctl.CtlError):
            ctl.set_playlists(self.path, ["../x"], offer_all=False)

    def test_bad_encode_setting_is_refused(self):
        with self.assertRaises(ctl.CtlError):
            ctl.set_encode(self.path, "ogg:96")
        self.assertNotIn("encode", tomllib.loads(self.path.read_text()))

    def test_multiline_array_and_table_preserved(self):
        self.path.write_text(
            'playlists = [\n  "Workout",\n  "Chill",\n]\n\n[extra]\nfoo = "bar"\n'
        )
        ctl.set_toml(self.path, "playlists", ["Run"])
        ctl.set_toml(self.path, "encode", "original")
        data = tomllib.loads(self.path.read_text())
        self.assertEqual(data["playlists"], ["Run"])
        self.assertEqual(data["encode"], "original")
        self.assertEqual(data["extra"]["foo"], "bar")

    def test_leading_dash_and_padded_dot_names_refused(self):
        for bad in ("-e evil", " ..", " .hidden", "bad\nname", "a\\b"):
            with self.assertRaises(ctl.CtlError, msg=bad):
                ctl._check_name(bad)

    def test_osa_passes_double_dash(self):
        fake = mock.Mock(returncode=0, stdout="ok\n", stderr="")
        with mock.patch("minamp.ctl.subprocess.run", return_value=fake) as run:
            ctl._osa("on run argv\nend run", "-e", "123")
        self.assertEqual(run.call_args[0][0][3:], ["--", "-e", "123"])


class AddFilesTest(unittest.TestCase):

    def test_copies_audio_and_skips_the_rest(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "MinAmp" / "Run").mkdir(parents=True)
            cfgfile = tmp / "server.toml"
            cfgfile.write_text(f'music_root = "{tmp / "MinAmp"}"\n')
            cfg = config_mod.load(cfgfile, require_token=False)
            note = tmp / "notes.txt"
            note.write_text("x")
            out = ctl.add_files(cfg, "Run", [FIXTURES / "one.mp3", FIXTURES / "one.mp3", note])
            self.assertEqual([Path(p).name for p in out["copied"]], ["one.mp3", "one 1.mp3"])
            self.assertEqual(out["skipped"], [str(note)])
        finally:
            shutil.rmtree(tmp)


class ExistingFolderTest(unittest.TestCase):
    """Folders made by hand keep working, whatever the rules for new playlists."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "MinAmp"
        self.names = ["-Chill-", "x" * 101, "Linked", "Trailing "]
        for name in self.names[:2] + self.names[3:]:
            (self.root / name).mkdir(parents=True)
        (self.tmp / "external").mkdir()
        (self.root / "Linked").symlink_to(self.tmp / "external")
        self.path = self.tmp / "server.toml"
        self.path.write_text(f'music_root = "{self.root}"\n')

    def test_can_be_picked_and_added_to(self):
        self.assertEqual(ctl.set_playlists(self.path, self.names, False), {"playlists": self.names})
        cfg = config_mod.load(self.path, require_token=False)
        for name in self.names:
            out = ctl.add_files(cfg, name, [FIXTURES / "one.mp3"])
            self.assertEqual(out["copied"], [str(self.root / name / "one.mp3")])

    def test_new_folders_still_follow_the_rules(self):
        for bad in ("-new", "y" * 101, "a\\b", "..", ".hidden", "a/b"):
            with self.assertRaises(ctl.CtlError, msg=bad):
                ctl.set_playlists(self.path, ["Fine", bad], False)
            with self.assertRaises(ctl.CtlError, msg=bad):
                ctl.new_playlist(self.path, bad)
        self.assertFalse((self.root / "Fine").exists())


class TracksTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "MinAmp"
        (self.root / "Workout").mkdir(parents=True)
        shutil.copy(FIXTURES / "one.mp3", self.root / "Workout" / "one.mp3")
        shutil.copy(FIXTURES / "two.m4a", self.root / "Workout" / "two.m4a")
        cfgfile = self.tmp / "server.toml"
        cfgfile.write_text(f'music_root = "{self.root}"\nencode = "original"\n'
                           f'cache_dir = "{self.tmp / "cache"}"\nstate_file = "{self.tmp / "state.json"}"\n')
        self.cfg = config_mod.load(cfgfile, require_token=False)
        lib = Library(self.root, self.cfg.cache_dir)
        self.served = {t["title"]: t["id"] for t in lib.tracks(playlist_id("Workout"))}

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_each_song_once_with_its_places(self):
        titles = list(self.served)
        on_watch = [self.served[titles[0]], "ffffffffffffffff"]
        self.cfg.state_file.write_text(json.dumps({"playlists": {playlist_id("Workout"): on_watch}}))
        music = [{"title": titles[0], "artist": "", "id": "A", "cloud": "matched", "file": "", "canGet": True},
                 {"title": "Not Here", "artist": "Someone", "id": "B", "cloud": "matched", "file": "",
                  "canGet": True}]
        with mock.patch.object(ctl.drift, "read_playlist", return_value=music):
            out = ctl.tracks(self.cfg, "Workout")
        rows = {r["title"]: r for r in out["songs"]}
        self.assertEqual((rows[titles[0]]["inMusic"], rows[titles[0]]["inFolder"], rows[titles[0]]["onWatch"]),
                         (True, True, True))
        self.assertEqual((rows["Not Here"]["inFolder"], rows["Not Here"]["canGet"]), (False, True))
        self.assertEqual((rows[titles[1]]["inMusic"], rows[titles[1]]["onWatch"]), (False, False))
        self.assertEqual(out["otherOnWatch"], 1)

    def test_folder_without_music_playlist(self):
        with mock.patch.object(ctl.drift, "read_playlist", side_effect=RuntimeError("no such playlist")):
            out = ctl.tracks(self.cfg, "Workout")
        self.assertFalse(out["musicPlaylist"])
        self.assertEqual({r["inMusic"] for r in out["songs"]}, {None})
        self.assertEqual(len(out["songs"]), 2)

    def test_drift_reports_without_moving_unless_asked(self):
        music = [{"title": "Test Song One", "artist": "Test Artist", "id": "A", "cloud": "", "file": "", "canGet": False}]
        with mock.patch.object(ctl.drift, "read_playlist", return_value=music), \
                mock.patch.object(ctl.drift, "move_to_trash") as trash:
            out = ctl.run_drift(self.cfg, "Workout", remove=False)
            self.assertEqual(len(out["extra"]), 1)
            trash.assert_not_called()
            ctl.run_drift(self.cfg, "Workout", remove=True)
            trash.assert_called_once()

    def test_drift_refuses_to_empty_a_folder_when_music_returns_nothing(self):
        with mock.patch.object(ctl.drift, "read_playlist", return_value=[]), \
                mock.patch.object(ctl.drift, "move_to_trash") as trash:
            with self.assertRaises(ctl.CtlError):
                ctl.run_drift(self.cfg, "Workout", remove=True)
            trash.assert_not_called()

    def test_status_lists_folders(self):
        out = ctl.status(self.cfg)
        self.assertEqual([(f["name"], f["tracks"], f["offered"]) for f in out["folders"]], [("Workout", 2, True)])
        self.assertNotIn("token", json.dumps(out).lower())


if __name__ == "__main__":
    unittest.main()
