"""Encode settings, the background encoder, and one real encode when LAME is installed."""
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

import mutagen

from minamp import encode
from minamp.library import Library, MAIN_PLAYLIST_ID

FIXTURES = Path(__file__).parent / "fixtures"


def fake_binary(folder: Path, name: str) -> str:
    p = folder / name
    p.write_text("#!/bin/sh\nexit 0\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


class ResolveTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.flame = fake_binary(self.tmp, "flame")
        self.lame = fake_binary(self.tmp, "lame")
        self.missing = str(self.tmp / "nope")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_auto_is_aac_80_whatever_is_installed(self):
        for flame, lame in ((self.flame, self.lame), (self.missing, self.missing)):
            e = encode.resolve("auto", flame, lame)
            self.assertEqual((e.name, e.binary, e.suffix, e.target_kbps), ("aac80", "/usr/bin/afconvert", ".m4a", 80))

    def test_aac_setting(self):
        e = encode.resolve("aac:96", self.missing, self.missing)
        self.assertEqual((e.name, e.args, e.suffix), ("aac96", ["-b", "96000"], ".m4a"))
        with self.assertRaises(encode.EncodeError):
            encode.resolve("aac:9", self.missing, self.missing)

    def test_flame_still_available(self):
        e = encode.resolve("flame:96", self.flame, self.lame)
        self.assertEqual((e.name, e.binary, e.args), ("flame-cbr96", self.flame, ["--cbr", "-b", "96"]))
        self.assertIsNone(encode.resolve("original", self.flame, self.lame))

    def test_explicit_settings(self):
        self.assertEqual(encode.resolve("flame:80", self.flame, self.lame).name, "flame-cbr80")
        self.assertEqual(encode.resolve("lame-vbr:5", self.flame, self.lame).args, ["-V", "5"])
        self.assertEqual(encode.resolve("lame-cbr:128", self.flame, self.lame).binary, self.lame)

    def test_bad_settings(self):
        for setting, flame, lame in (("flame:96", self.missing, self.lame), ("lame-vbr:7", self.flame, self.missing),
                                     ("flame:500", self.flame, self.lame), ("ogg:96", self.flame, self.lame)):
            with self.assertRaises(encode.EncodeError, msg=setting):
                encode.resolve(setting, flame, lame)

    def test_needed(self):
        e = encode.resolve("flame:96", self.flame, self.lame)
        self.assertTrue(e.needed(Path("a.m4a"), 256))
        self.assertTrue(e.needed(Path("a.mp3"), 320))
        self.assertTrue(e.needed(Path("a.mp3"), None))
        self.assertFalse(e.needed(Path("a.mp3"), 128))     # within 32 kbps: leave it alone


class CopyEncoder(encode.Encoder):
    """Stands in for LAME: 'encodes' by copying a fixture mp3."""

    def __init__(self, name="test-enc"):
        super().__init__(name, "copy", [], 64)
        self.calls = 0

    def encode(self, src, dst):
        self.calls += 1
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURES / "one.mp3", dst)
        encode.copy_tags(src, dst)


class LibraryEncodeTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "music"
        self.root.mkdir()
        shutil.copy(FIXTURES / "two.m4a", self.root / "two.m4a")
        self.cache = self.tmp / "cache"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_songs_listed_once_encoded(self):
        enc = CopyEncoder()
        lib = Library(self.root, self.cache, min_interval=0, encoder=enc)
        lib.wait_for_encoding()
        tracks = lib.tracks(MAIN_PLAYLIST_ID)
        self.assertEqual(len(tracks), 1)
        t = tracks[0]
        self.assertEqual(t["format"], "mp3")
        self.assertEqual(t["title"], "Test Song Two (feat. Someone)")
        self.assertEqual(t["bytes"], (FIXTURES / "one.mp3").stat().st_size)
        served = lib.track(t["id"])
        self.assertTrue(served["file"].startswith(str(self.cache / "encoded")))
        self.assertEqual(served["path"], str(self.root / "two.m4a"))        # art still comes from the original
        self.assertEqual(mutagen.File(served["file"], easy=True)["title"], ["Test Song Two (feat. Someone)"])
        self.assertEqual(lib.pending, 0)
        lib.refresh(force=True)
        self.assertEqual(enc.calls, 1)                                      # encoded once, then cached

    def test_new_setting_gives_new_ids_and_drops_old_copies(self):
        a = Library(self.root, self.cache, min_interval=0, encoder=CopyEncoder("enc-a"))
        a.wait_for_encoding()
        id_a = a.tracks(MAIN_PLAYLIST_ID)[0]["id"]
        b = Library(self.root, self.cache, min_interval=0, encoder=CopyEncoder("enc-b"))
        b.wait_for_encoding()
        id_b = b.tracks(MAIN_PLAYLIST_ID)[0]["id"]
        self.assertNotEqual(id_a, id_b)
        self.assertEqual([f.name.split("-", 1)[1] for f in (self.cache / "encoded").glob("*.mp3")], ["enc-b.mp3"])

    def test_needed_by_bitrate_for_mp3_and_m4a(self):
        e = encode.Encoder("x", "/bin/true", [], 96)
        self.assertFalse(e.needed(Path("a.mp3"), 128))
        self.assertFalse(e.needed(Path("a.m4a"), 96))
        self.assertTrue(e.needed(Path("a.m4a"), 256))
        self.assertTrue(e.needed(Path("a.m4a"), 0))       # unknown bitrate: encode

    def test_small_mp3_served_as_is(self):
        shutil.copy(FIXTURES / "one.mp3", self.root / "one.mp3")     # tiny file: low bitrate
        enc = CopyEncoder()
        enc.target_kbps = 320
        lib = Library(self.root, self.cache, min_interval=0, encoder=enc)
        lib.wait_for_encoding()
        files = {Path(lib.track(t["id"])["file"]).name for t in lib.tracks(MAIN_PLAYLIST_ID)}
        self.assertIn("one.mp3", files)

    def test_old_cache_gets_bitrate(self):
        shutil.copy(FIXTURES / "one.mp3", self.root / "one.mp3")
        Library(self.root, self.cache, min_interval=0).refresh(force=True)
        import json
        data = json.loads((self.cache / "library.json").read_text())
        for e in data.values():
            e.pop("kbps", None)                                  # as written by an older version
        (self.cache / "library.json").write_text(json.dumps(data))
        enc = CopyEncoder()
        enc.target_kbps = 320
        lib = Library(self.root, self.cache, min_interval=0, encoder=enc)
        lib.wait_for_encoding()
        files = {Path(lib.track(t["id"])["file"]).name for t in lib.tracks(MAIN_PLAYLIST_ID)}
        self.assertIn("one.mp3", files)                          # small mp3 still served as is

    def test_failed_encode_is_not_listed(self):
        class Broken(CopyEncoder):
            def encode(self, src, dst):
                raise encode.EncodeError("boom")
        lib = Library(self.root, self.cache, min_interval=0, encoder=Broken())
        lib.wait_for_encoding()
        self.assertEqual(lib.tracks(MAIN_PLAYLIST_ID), [])


@unittest.skipUnless(encode.find("lame"), "LAME not installed")
class RealAacTest(unittest.TestCase):
    """Apple's AAC encoder is on every Mac, so this always runs there."""

    def test_encodes_m4a_with_tags(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            out = tmp / "out.m4a"
            encode.resolve("aac:80").encode(FIXTURES / "two.m4a", out)
            f = mutagen.File(out, easy=True)
            src = mutagen.File(FIXTURES / "two.m4a", easy=True)
            self.assertEqual(f["title"], src["title"])
            self.assertEqual(f["artist"], src["artist"])
            self.assertLess(f.info.bitrate, 100_000)
        finally:
            shutil.rmtree(tmp)


class RealLameTest(unittest.TestCase):

    def test_lame_v7_encode(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            e = encode.resolve("lame-vbr:7", str(tmp / "none"), "")
            out = tmp / "out.mp3"
            e.encode(FIXTURES / "two.m4a", out)
            f = mutagen.File(out, easy=True)
            self.assertEqual(type(f).__name__, "EasyMP3")
            self.assertEqual(f["artist"], ["Test Artist"])
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
