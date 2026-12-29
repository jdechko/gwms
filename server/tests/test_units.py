"""Config, auth limiter and drift-check matching."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from minamp import auth, config, drift

FIXTURES = Path(__file__).parent / "fixtures"


class ConfigTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_token_comes_from_environment(self):
        cfg = config.load(self.tmp / "missing.toml", env={"MINAMP_TOKEN": "x" * 40})
        self.assertEqual(cfg.token, "x" * 40)
        self.assertEqual(cfg.port, 8765)

    def test_short_or_missing_token_is_refused(self):
        for env in ({}, {"MINAMP_TOKEN": "short"}):
            with self.assertRaises(config.ConfigError):
                config.load(self.tmp / "missing.toml", env=env)

    def test_file_settings(self):
        f = self.tmp / "server.toml"
        f.write_text('port = 9000\nmusic_root = "~/Music/Test"\n')
        cfg = config.load(f, env={"MINAMP_TOKEN": "x" * 40})
        self.assertEqual(cfg.port, 9000)
        self.assertEqual(cfg.music_root, Path.home() / "Music" / "Test")

    def test_token_in_file_is_refused(self):
        f = self.tmp / "server.toml"
        f.write_text('token = "' + "x" * 40 + '"\n')
        with self.assertRaises(config.ConfigError):
            config.load(f, env={"MINAMP_TOKEN": "x" * 40})


class GuardTest(unittest.TestCase):

    def setUp(self):
        self.now = 0.0
        self.guard = auth.Guard("secret-token", clock=lambda: self.now)

    def test_ok_and_bad(self):
        self.assertEqual(self.guard.check("Bearer secret-token", "a"), "ok")
        self.assertEqual(self.guard.check("Bearer nope", "a"), "bad")
        self.assertEqual(self.guard.check("secret-token", "a"), "bad")   # missing "Bearer "
        self.assertEqual(self.guard.check("", "a"), "bad")

    def test_block_after_failures_then_release(self):
        for _ in range(auth.MAX_FAILURES):
            self.guard.check("Bearer nope", "a")
        self.assertEqual(self.guard.check("Bearer secret-token", "a"), "blocked")
        self.assertEqual(self.guard.check("Bearer secret-token", "b"), "ok")   # other clients unaffected
        self.now += auth.BLOCK_SEC + 1
        self.assertEqual(self.guard.check("Bearer secret-token", "a"), "ok")

    def test_old_failures_expire(self):
        for _ in range(auth.MAX_FAILURES - 1):
            self.guard.check("Bearer nope", "a")
        self.now += auth.WINDOW_SEC + 1
        self.assertEqual(self.guard.check("Bearer nope", "a"), "bad")
        self.assertEqual(self.guard.check("Bearer secret-token", "a"), "ok")


    def test_old_clients_are_forgotten(self):
        for c in ("a", "b", "c"):
            self.guard.check("Bearer nope", c)
        self.now += auth.WINDOW_SEC + 61
        self.guard.check("Bearer secret-token", "d")
        self.assertEqual(self.guard._failures, {})

    def test_ipv6_grouped_by_64_prefix_and_bounded(self):
        for i in range(auth.MAX_FAILURES):
            self.guard.check("Bearer nope", f"2001:db8:1:2::{i + 1}")
        self.assertEqual(self.guard.check("Bearer secret-token", "2001:db8:1:2::9999"), "blocked")
        self.assertEqual(self.guard.check("Bearer secret-token", "2001:db8:1:3::1"), "ok")
        for i in range(auth.MAX_CLIENTS + 50):
            self.guard.check("Bearer nope", f"client-{i}")
        self.assertLessEqual(len(self.guard._failures), auth.MAX_CLIENTS)


class DriftTest(unittest.TestCase):

    def test_normalize(self):
        cases = {
            "Keep On Runnin' (2019 Remaster)": "keep on runnin",
            "Hello (Single Edit)": "hello",
            "Durch Die Nacht (feat. Nachtwind)": "durch die nacht",
            "Song - Remastered 2011": "song",
            "Déjà Vu": "deja vu",
            "Rock & Roll": "rock and roll",
            "Running from You": "running from you",
            "Song feat. Someone": "song",
        }
        for raw, want in cases.items():
            self.assertEqual(drift.normalize(raw), want, raw)

    def test_compare(self):
        playlist = [
            {"artist": "Desert Band", "title": "Keep On Runnin' (2019 Remaster)"},
            {"artist": "Loud Band", "title": "Running from You"},
            {"artist": "Some Singer", "title": "Hello"},
            {"artist": "Eisenband", "title": "Durch Die Nacht (feat. Nachtwind)"},
        ]
        folder = [
            {"artist": "Desert Band", "title": "Keep On Runnin'", "path": "/m/01.m4a"},
            {"artist": "Loud Band", "title": "Running From You", "path": "/m/02.m4a"},
            {"artist": "Eisenband & Nachtwind", "title": "Durch die Nacht", "path": "/m/03.m4a"},
            {"artist": "Someone Else", "title": "Hello", "path": "/m/04.m4a"},      # different artist
            {"artist": "Old Band", "title": "Dropped Song", "path": "/m/05.m4a"},
        ]
        missing, extra = drift.compare(playlist, folder)
        self.assertEqual([s["title"] for s in missing], ["Hello"])
        self.assertEqual([f["path"] for f in extra], ["/m/04.m4a", "/m/05.m4a"])

    def test_artist_match_uses_word_boundaries(self):
        self.assertFalse(drift._artists_match("Air", "Fairport Convention"))
        self.assertTrue(drift._artists_match("Air", "Air & Friends"))

    def test_parse_tracks_output_handles_tabs_and_newlines(self):
        raw = (
            f"Art\tist{drift._US}Title\n--files--{drift._US}ID1{drift._US}matched{drift._RS}"
            f"{drift._GS}"
            f"ID1{drift._US}/Music/track\t1.m4a{drift._RS}"
        )
        songs = drift._parse_tracks_output(raw)
        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0]["artist"], "Art\tist")
        self.assertEqual(songs[0]["title"], "Title\n--files--")
        self.assertEqual(songs[0]["file"], "/Music/track\t1.m4a")
        self.assertTrue(songs[0]["canGet"])

    def test_read_playlist_terminates_osascript_options(self):
        from unittest import mock
        fake = mock.Mock(returncode=0, stdout=drift._GS, stderr="")
        with mock.patch("minamp.drift.subprocess.run", return_value=fake) as run:
            drift.read_playlist("-e evil")
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:3], ["osascript", "-e", drift._TRACKS_SCRIPT])
        self.assertEqual(cmd[3:], ["--", "-e evil"])

    def test_cli_uses_playlist_subfolder_and_refuses_empty_trash(self):
        from unittest import mock
        tmp = Path(tempfile.mkdtemp())
        try:
            root = tmp / "MinAmp"
            (root / "Workout").mkdir(parents=True)
            shutil.copy(FIXTURES / "one.mp3", root / "Workout" / "01 One.mp3")
            cfg_path = tmp / "server.toml"
            cfg_path.write_text(f'music_root = "{root}"\n')
            with mock.patch.object(drift, "read_playlist", return_value=[]), \
                    mock.patch.object(drift, "move_to_trash") as trash:
                with self.assertRaises(SystemExit):
                    drift.main(["Workout", "--remove", "--config", str(cfg_path)])
                trash.assert_not_called()
        finally:
            shutil.rmtree(tmp)

    def test_duplicates_match_once(self):
        playlist = [{"artist": "A", "title": "Song"}, {"artist": "A", "title": "Song"}]
        folder = [{"artist": "A", "title": "Song", "path": "/m/1.mp3"}]
        missing, extra = drift.compare(playlist, folder)
        self.assertEqual((len(missing), extra), (1, []))

    def test_read_folder_uses_tags(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            shutil.copy(FIXTURES / "one.mp3", tmp / "01 One.mp3")
            (tmp / "cover.jpg").write_bytes(b"x")
            files = drift.read_folder(tmp)
            self.assertEqual([(f["artist"], f["title"]) for f in files], [("Test Artist", "Test Song One")])
        finally:
            shutil.rmtree(tmp)


class SyncLogTest(unittest.TestCase):

    def test_ignores_web_requests_and_splits_failed_retries(self):
        from minamp import synclog
        tmp = Path(tempfile.mkdtemp())
        try:
            log = tmp / "server.log"
            log.write_text(
                "2026-12-20 10:00:00,000 GET /v1/playlists 200 100 5ms\n"
                "2026-12-20 10:00:01,000 GET /v1/tracks/0123456789abcdef 500 50 10ms\n"
                "2026-12-20 10:00:02,000 GET /web/api/status 200 200 5ms\n"
                "2026-12-20 10:00:03,000 GET /v1/playlists 200 100 5ms\n"
                "2026-12-20 10:00:04,000 POST /v1/watch/state 200 10 2ms\n"
            )
            syncs = synclog.split_syncs(list(synclog.parse(log)))
            self.assertEqual(len(syncs), 2)
        finally:
            shutil.rmtree(tmp)


@unittest.skipUnless(shutil.which("zsh"), "needs zsh")
class LoadSecretsTest(unittest.TestCase):

    LOADER = Path(__file__).resolve().parent.parent / "scripts" / "load-secrets.zsh"

    def load(self, line):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "secrets.env"
            env.write_text(line)
            script = 'source "$1"; load_secrets "$2" KEY; print -rn -- "${KEY-unset}"'
            return subprocess.run(["zsh", "-fc", script, "-", str(self.LOADER), str(env)],
                                  capture_output=True, text=True, check=True).stdout

    def test_values(self):
        cases = {
            "KEY=abc123": "abc123",
            "KEY=abc123   # my token": "abc123",
            "export KEY=abc123": "abc123",
            "  KEY = abc123 \r\n": "abc123",
            "KEY='a # b'  # note": "a # b",
            'KEY="pa$$word;`id`$(id)"': "pa$$word;`id`$(id)",
            "KEY=pa$word;x#y": "pa$word;x#y",
            "KEY='abc'def": "'abc'def",
            "KEY=   # nothing yet": "",
            "KEY=": "",
            "# KEY=old": "unset",
            "OTHER=1": "unset",
        }
        for line, want in cases.items():
            self.assertEqual(self.load(line), want, line)


if __name__ == "__main__":
    unittest.main()
