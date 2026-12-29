"""Endpoint, auth and Range tests against a real server on a free port."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from minamp import auth
from minamp.config import Config
from minamp.library import MAIN_PLAYLIST_ID, Library, playlist_id
from minamp.server import make_server

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "t" * 40


class ServerTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "music"
        (root / "Workout").mkdir(parents=True)
        (root / "Empty").mkdir()
        shutil.copy(FIXTURES / "one.mp3", root / "Workout" / "01 One.mp3")
        shutil.copy(FIXTURES / "two.m4a", root / "Workout" / "02 Two.m4a")
        (root / "Workout" / "notes.txt").write_text("ignored")
        self.cfg = Config(token=TOKEN, music_root=root, port=0, cache_dir=self.tmp / "cache",
                          log_dir=self.tmp / "logs", state_file=self.tmp / "state.json")
        self.library = Library(root, self.cfg.cache_dir, min_interval=0)
        self.server = make_server(self.cfg, self.library)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp)

    def request(self, method, path, token=TOKEN, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = dict(headers or {})
        if token:
            h["Authorization"] = f"Bearer {token}"
        conn.request(method, path, body=body, headers=h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r, data

    def get_json(self, path):
        """The list inside a list response ({"playlists": [...]} or {"tracks": [...]})."""
        r, data = self.request("GET", path)
        self.assertEqual(r.status, 200, data)
        body = json.loads(data)
        self.assertIsInstance(body, dict)          # Connect IQ needs an object at the top level
        return body["playlists"] if "playlists" in body else body["tracks"]

    def workout_tracks(self):
        return self.get_json(f"/v1/playlists/{playlist_id('Workout')}")

    # --- endpoints -------------------------------------------------------
    def test_playlists(self):
        lists = {p["name"]: p for p in self.get_json("/v1/playlists")}
        self.assertEqual(lists["Workout"]["trackCount"], 2)
        self.assertEqual(lists["Empty"]["trackCount"], 0)
        self.assertEqual(lists["Workout"]["id"], playlist_id("Workout"))

    def test_playlist_pages(self):
        pid = playlist_id("Workout")
        r, data = self.request("GET", f"/v1/playlists/{pid}?limit=1&offset=0")
        first = json.loads(data)
        self.assertEqual((len(first["tracks"]), first["total"], first["next"]), (1, 2, 1))
        self.assertEqual(set(first["tracks"][0]), {"id", "title", "artist", "album", "bytes", "format", "art"})
        r, data = self.request("GET", f"/v1/playlists/{pid}?limit=1&offset=1")
        second = json.loads(data)
        self.assertIsNone(second["next"])
        self.assertEqual([first["tracks"][0]["id"], second["tracks"][0]["id"]],
                         [t["id"] for t in self.workout_tracks()])
        r, _ = self.request("GET", f"/v1/playlists/{pid}?limit=x")
        self.assertEqual(r.status, 400)

    def test_no_main_playlist_when_folder_has_only_subfolders(self):
        ids = [p["id"] for p in self.get_json("/v1/playlists")]
        self.assertNotIn(MAIN_PLAYLIST_ID, ids)

    def test_loose_files_form_main_playlist(self):
        shutil.copy(FIXTURES / "one.mp3", self.cfg.music_root / "Loose.mp3")
        lists = {p["id"]: p for p in self.get_json("/v1/playlists")}
        self.assertEqual(lists[MAIN_PLAYLIST_ID]["name"], "music")      # named after the folder
        self.assertEqual(lists[MAIN_PLAYLIST_ID]["trackCount"], 1)
        tracks = self.get_json(f"/v1/playlists/{MAIN_PLAYLIST_ID}")
        self.assertEqual(tracks[0]["title"], "Test Song One")

    def test_main_playlist_id_survives_folder_change(self):
        other = self.tmp / "Other Folder"
        other.mkdir()
        shutil.copy(FIXTURES / "two.m4a", other / "x.m4a")
        lib = Library(other, self.tmp / "cache2", min_interval=0)
        self.assertEqual([p["id"] for p in lib.playlists()], [MAIN_PLAYLIST_ID])
        self.assertEqual(lib.playlists()[0]["name"], "Other Folder")

    def test_playlist_tracks_have_tags(self):
        tracks = self.workout_tracks()
        self.assertEqual([t["title"] for t in tracks], ["Test Song One", "Test Song Two (feat. Someone)"])
        one = tracks[0]
        self.assertEqual((one["artist"], one["album"], one["durationSec"]), ("Test Artist", "Test Album", 1))
        self.assertEqual(one["bytes"], (FIXTURES / "one.mp3").stat().st_size)
        self.assertEqual(len(one["id"]), 16)
        self.assertTrue(one["hash"].startswith(one["id"]))
        self.assertEqual([t["format"] for t in tracks], ["mp3", "m4a"])

    def test_unknown_playlist_is_404(self):
        r, _ = self.request("GET", "/v1/playlists/000000000000")
        self.assertEqual(r.status, 404)

    def test_track_download(self):
        for t, ctype, fixture in zip(self.workout_tracks(), ("audio/mpeg", "audio/mp4"), ("one.mp3", "two.m4a")):
            r, data = self.request("GET", f"/v1/tracks/{t['id']}")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.getheader("Content-Type"), ctype)
            self.assertEqual(int(r.getheader("Content-Length")), len(data))
            self.assertEqual(data, (FIXTURES / fixture).read_bytes())

    def test_track_ids_stable_across_rename(self):
        before = self.workout_tracks()[0]["id"]
        src = self.cfg.music_root / "Workout" / "01 One.mp3"
        src.rename(src.with_name("03 Renamed.mp3"))
        ids = [t["id"] for t in self.workout_tracks()]
        self.assertIn(before, ids)

    def test_new_file_is_picked_up(self):
        shutil.copy(FIXTURES / "one.mp3", self.cfg.music_root / "Empty" / "a.mp3")
        lists = {p["name"]: p for p in self.get_json("/v1/playlists")}
        self.assertEqual(lists["Empty"]["trackCount"], 1)

    def test_unknown_track_is_404(self):
        r, _ = self.request("GET", "/v1/tracks/0000000000000000")
        self.assertEqual(r.status, 404)

    def test_unknown_path_is_404(self):
        r, _ = self.request("GET", "/v1/nope")
        self.assertEqual(r.status, 404)

    def test_art_original_and_scaled(self):
        tid = self.workout_tracks()[1]["id"]
        r, data = self.request("GET", f"/v1/tracks/{tid}/art")
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "image/jpeg"))
        self.assertEqual(data, (FIXTURES / "cover.jpg").read_bytes())
        r, data = self.request("GET", f"/v1/tracks/{tid}/art?size=32")
        self.assertEqual(r.status, 200)
        self.assertTrue(data.startswith(b"\xff\xd8"))

    def test_art_ids(self):
        one, two = self.workout_tracks()
        self.assertEqual(one["art"], two["art"])            # same cover in both fixtures
        self.assertEqual(len(one["art"]), 12)

    def test_art_token_in_query(self):
        tid = self.workout_tracks()[1]["id"]
        r, data = self.request("GET", f"/v1/tracks/{tid}/art?size=32&token={TOKEN}", token=None)
        self.assertEqual(r.status, 200)
        r, _ = self.request("GET", f"/v1/tracks/{tid}/art?token=wrong", token=None)
        self.assertEqual(r.status, 401)
        # Only the art route takes a token in the query.
        r, _ = self.request("GET", f"/v1/playlists?token={TOKEN}", token=None)
        self.assertEqual(r.status, 401)
        r, _ = self.request("GET", f"/v1/tracks/{tid}?token={TOKEN}", token=None)
        self.assertEqual(r.status, 401)

    def test_mp3_art(self):
        tid = self.workout_tracks()[0]["id"]
        r, data = self.request("GET", f"/v1/tracks/{tid}/art")
        self.assertEqual(r.status, 200)
        self.assertEqual(data, (FIXTURES / "cover.jpg").read_bytes())

    def test_watch_state(self):
        body = json.dumps({"playlists": {playlist_id("Workout"): ["abc"]}, "syncedAt": "2026-12-19T17:00:00Z",
                           "result": "ok"})
        r, _ = self.request("POST", "/v1/watch/state", body=body, headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 200)
        saved = json.loads(self.cfg.state_file.read_text())
        self.assertEqual(saved["playlists"], {playlist_id("Workout"): ["abc"]})
        self.assertIn("receivedAt", saved)

    def test_page_carries_a_listing_version(self):
        pid = playlist_id("Workout")
        r, data = self.request("GET", f"/v1/playlists/{pid}?limit=1&offset=0")
        v1 = json.loads(data)["version"]
        os.remove(self.cfg.music_root / "Workout" / "01 One.mp3")
        r, data = self.request("GET", f"/v1/playlists/{pid}?limit=1&offset=0")
        self.assertNotEqual(json.loads(data)["version"], v1)

    def test_track_removed_since_the_scan_is_404(self):
        self.library.min_interval = 60
        tid = self.workout_tracks()[0]["id"]
        os.remove(self.cfg.music_root / "Workout" / "01 One.mp3")
        r, _ = self.request("GET", f"/v1/tracks/{tid}")
        self.assertEqual(r.status, 404)

    def post_state(self, body):
        r, _ = self.request("POST", "/v1/watch/state", body=json.dumps(body),
                            headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 200)

    def test_watch_state_in_parts(self):
        base = {"syncedAt": "2026-12-20T08:00:00Z", "result": "ok", "parts": 3}
        self.post_state({**base, "part": 0, "playlists": {"aaa": ["1", "2"]}})
        self.post_state({**base, "part": 1, "playlists": {"aaa": ["3"], "bbb": []}})
        self.assertFalse(self.cfg.state_file.exists())              # not saved until the last part
        self.post_state({**base, "part": 2, "playlists": {"ccc": ["4"]}})
        saved = json.loads(self.cfg.state_file.read_text())
        self.assertEqual(saved["playlists"], {"aaa": ["1", "2", "3"], "bbb": [], "ccc": ["4"]})
        self.assertEqual(saved["syncedAt"], base["syncedAt"])

    def test_watch_state_parts_from_another_sync_start_over(self):
        self.post_state({"syncedAt": "A", "parts": 2, "part": 0, "playlists": {"old": ["x"]}})
        self.post_state({"syncedAt": "B", "parts": 2, "part": 0, "playlists": {"new": ["1"]}})
        self.post_state({"syncedAt": "B", "parts": 2, "part": 1, "playlists": {"new": ["2"]}})
        self.assertEqual(json.loads(self.cfg.state_file.read_text())["playlists"], {"new": ["1", "2"]})

    def test_watch_state_rejects_bad_body(self):
        for body in ("not json", json.dumps({"playlists": {"x": [1]}}), json.dumps([1])):
            r, _ = self.request("POST", "/v1/watch/state", body=body)
            self.assertEqual(r.status, 400, body)
        self.assertFalse(self.cfg.state_file.exists())

    # --- auth ------------------------------------------------------------
    def test_missing_or_wrong_token_is_401(self):
        tid = self.workout_tracks()[0]["id"]
        # 4 failures here plus the POST below stay under the block limit (5).
        for path in ("/v1/playlists", f"/v1/tracks/{tid}"):
            r, _ = self.request("GET", path, token=None)
            self.assertEqual(r.status, 401, path)
            r, _ = self.request("GET", path, token="wrong")
            self.assertEqual(r.status, 401, path)
        r, _ = self.request("POST", "/v1/watch/state", token=None, body="{}")
        self.assertEqual(r.status, 401)

    def test_repeated_failures_are_blocked(self):
        for _ in range(auth.MAX_FAILURES - 1):
            r, _ = self.request("GET", "/v1/playlists", token="wrong")
            self.assertEqual(r.status, 401)
        r, _ = self.request("GET", "/v1/playlists", token="wrong")
        self.assertEqual(r.status, 401)
        r, _ = self.request("GET", "/v1/playlists")   # even the right token, while blocked
        self.assertEqual(r.status, 429)

    def test_logs_hold_no_names(self):
        self.workout_tracks()
        import logging
        for h in logging.getLogger("minamp").handlers:
            h.flush()
        log_file = self.cfg.log_dir / "server.log"
        if log_file.exists():
            self.assertNotIn("Workout", log_file.read_text())

    # --- Range -----------------------------------------------------------
    def track_bytes(self):
        t = self.workout_tracks()[0]
        return t["id"], (FIXTURES / "one.mp3").read_bytes()

    def test_range_start_end(self):
        tid, full = self.track_bytes()
        r, data = self.request("GET", f"/v1/tracks/{tid}", headers={"Range": "bytes=10-19"})
        self.assertEqual(r.status, 206)
        self.assertEqual(data, full[10:20])
        self.assertEqual(r.getheader("Content-Range"), f"bytes 10-19/{len(full)}")
        self.assertEqual(r.getheader("Content-Length"), "10")

    def test_range_open_ended(self):
        tid, full = self.track_bytes()
        r, data = self.request("GET", f"/v1/tracks/{tid}", headers={"Range": "bytes=100-"})
        self.assertEqual((r.status, data), (206, full[100:]))

    def test_range_suffix(self):
        tid, full = self.track_bytes()
        r, data = self.request("GET", f"/v1/tracks/{tid}", headers={"Range": "bytes=-50"})
        self.assertEqual((r.status, data), (206, full[-50:]))

    def test_range_end_past_file_is_clamped(self):
        tid, full = self.track_bytes()
        r, data = self.request("GET", f"/v1/tracks/{tid}", headers={"Range": f"bytes=5-{len(full) + 100}"})
        self.assertEqual((r.status, data), (206, full[5:]))

    def test_range_unsatisfiable(self):
        tid, full = self.track_bytes()
        for rng in (f"bytes={len(full)}-", "bytes=20-10", "items=0-5", "bytes=-"):
            r, _ = self.request("GET", f"/v1/tracks/{tid}", headers={"Range": rng})
            self.assertEqual(r.status, 416, rng)
            self.assertEqual(r.getheader("Content-Range"), f"bytes */{len(full)}")

    def test_watch_state_parts_retried_and_out_of_order(self):
        base = {"syncedAt": "2026-12-20T09:00:00Z", "result": "ok", "parts": 2}
        self.post_state({**base, "part": 1, "playlists": {"aaa": ["2"]}})
        self.post_state({**base, "part": 1, "playlists": {"aaa": ["2"]}})  # retry should not duplicate
        self.post_state({**base, "part": 0, "playlists": {"aaa": ["1"]}})  # arrives second
        saved = json.loads(self.cfg.state_file.read_text())
        self.assertEqual(saved["playlists"], {"aaa": ["1", "2"]})

    def test_watch_state_rejects_bool_part_and_bad_content_length(self):
        body = json.dumps({"playlists": {"a": []}, "part": False, "parts": True})
        r, _ = self.request("POST", "/v1/watch/state", body=body)
        self.assertEqual(r.status, 400)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/v1/watch/state")
        conn.putheader("Authorization", f"Bearer {TOKEN}")
        conn.putheader("Content-Length", "not-a-number")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()

    def test_head(self):
        tid, full = self.track_bytes()
        r, data = self.request("HEAD", f"/v1/tracks/{tid}")
        self.assertEqual((r.status, data), (200, b""))
        self.assertEqual(int(r.getheader("Content-Length")), len(full))
        self.assertEqual(r.getheader("Accept-Ranges"), "bytes")


if __name__ == "__main__":
    unittest.main()
