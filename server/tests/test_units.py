"""Config, auth limiter and drift-check matching."""
import shutil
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


if __name__ == "__main__":
    unittest.main()
