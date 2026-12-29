"""The phone page: sign-in, the session cookie, and that its API is closed without one."""
import http.client
import json
import time
import shutil
import tempfile
import threading
import tomllib
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from minamp import web
from minamp import secrets_file
from minamp.config import Config
from minamp.library import Library
from minamp.server import make_server

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "t" * 40
PASSWORD = "correct horse"


class WebTest(unittest.TestCase):
    password = PASSWORD

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "music"
        (root / "Workout").mkdir(parents=True)
        shutil.copy(FIXTURES / "one.mp3", root / "Workout" / "01 One.mp3")
        self.cfg_path = self.tmp / "server.toml"
        self.cfg_path.write_text(f'music_root = "{root}"\ncache_dir = "{self.tmp / "cache"}"\n'
                                 f'state_file = "{self.tmp / "state.json"}"\nlog_dir = "{self.tmp / "logs"}"\nencode = "original"\n')
        self.cfg = Config(token=TOKEN, web_password=self.password, music_root=root, port=0,
                          cache_dir=self.tmp / "cache", log_dir=self.tmp / "logs",
                          state_file=self.tmp / "state.json")
        self.server = make_server(self.cfg, Library(root, self.cfg.cache_dir, min_interval=0),
                                  cfg_path=self.cfg_path)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.restarts = mock.patch.object(web, "restart_soon").start()

    def tearDown(self):
        mock.patch.stopall()
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp)

    def request(self, method, path, body=None, cookie=None, header=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {}
        if body is not None:
            h["Content-Type"] = "application/json"
            if header:
                h["X-MinAmp"] = "1"
        if cookie:
            h["Cookie"] = cookie
        conn.request(method, path, body=None if body is None else json.dumps(body), headers=h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r, data

    def login(self, password=PASSWORD):
        r, _ = self.request("POST", "/web/login", {"password": password})
        cookie = r.getheader("Set-Cookie") or ""
        return r.status, cookie.split(";")[0]


class PasswordTest(WebTest):

    def setUp(self):
        super().setUp()
        self.secrets = self.tmp / "secrets.env"
        self.secrets.write_text(f'MINAMP_TOKEN={TOKEN}\nexport MINAMP_WEB_PASSWORD="{PASSWORD}"  # phone\n')
        self.cfg.secrets_path = self.secrets
        self.server.shutdown()
        self.server.server_close()
        self.server = make_server(self.cfg, Library(self.cfg.music_root, self.cfg.cache_dir, min_interval=0),
                                  cfg_path=self.cfg_path)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def change(self, current, new, cookie):
        return self.request("POST", "/web/api/password", {"current": current, "new": new}, cookie=cookie)[0]

    def test_change_keeps_this_phone_and_signs_out_the_old_password(self):
        _, old = self.login()
        r = self.change(PASSWORD, "a new # pass word", old)
        self.assertEqual(r.status, 200)
        new = r.getheader("Set-Cookie").split(";")[0]
        self.assertEqual(self.request("GET", "/web/api/status", cookie=old)[0].status, 401)
        self.assertEqual(self.request("GET", "/web/api/status", cookie=new)[0].status, 200)
        self.assertEqual(self.login()[0], 401)
        self.assertEqual(self.login("a new # pass word")[0], 200)
        self.assertEqual(secrets_file.read_password(self.secrets), "a new # pass word")
        self.assertIn(f"MINAMP_TOKEN={TOKEN}\n", self.secrets.read_text())
        self.assertEqual(self.secrets.stat().st_mode & 0o777, 0o600)

    def test_bad_requests_change_nothing(self):
        _, cookie = self.login()
        before = self.secrets.read_text()
        for current, new in (("wrong one", "long enough"), (PASSWORD, "short"), (PASSWORD, "has ' quote"),
                             (PASSWORD, "two\nlines here")):
            self.assertEqual(self.change(current, new, cookie).status, 400)
        self.assertEqual(self.secrets.read_text(), before)

    def test_a_change_made_on_the_mac_is_picked_up(self):
        secrets_file.write_password(self.secrets, "set from the mac")
        self.assertEqual(self.login("set from the mac")[0], 200)


class SignInTest(WebTest):

    def test_page_loads_without_signing_in(self):
        r, data = self.request("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn(b"MinAmp", data)
        self.assertNotIn(PASSWORD.encode(), data)
        self.assertNotIn(TOKEN.encode(), data)
        self.assertNotIn("unsafe-inline", r.getheader("Content-Security-Policy").split("script-src")[1].split(";")[0])
        r, js = self.request("GET", "/web/app.js")
        self.assertEqual((r.status, r.getheader("Content-Type").split(";")[0]), (200, "text/javascript"))
        self.assertIn(b"/web/api/status", js)

    def test_api_needs_a_session(self):
        r, _ = self.request("GET", "/web/api/status")
        self.assertEqual(r.status, 401)
        r, _ = self.request("GET", "/web/api/status", cookie="minamp_session=9999999999.forged")
        self.assertEqual(r.status, 401)

    def test_watch_token_is_not_a_web_password(self):
        status, _ = self.login(TOKEN)
        self.assertEqual(status, 401)

    def test_good_password_gives_a_secure_cookie(self):
        r, _ = self.request("POST", "/web/login", {"password": PASSWORD})
        self.assertEqual(r.status, 200)
        set_cookie = r.getheader("Set-Cookie")
        for part in ("HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(part, set_cookie)
        cookie = set_cookie.split(";")[0]
        r, data = self.request("GET", "/web/api/status", cookie=cookie)
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(data)["folders"][0]["name"], "Workout")

    def test_session_survives_a_restart_but_not_a_new_password(self):
        _, cookie = self.login()
        value = cookie.split("=", 1)[1]
        self.assertTrue(web.WebAuth(PASSWORD).valid(cookie))
        self.assertFalse(web.WebAuth("another password").valid(cookie))
        expires = int(value.split(".")[0])
        self.assertFalse(web.WebAuth(PASSWORD, clock=lambda: expires + 1).valid(cookie))

    def test_wrong_passwords_lock_out(self):
        for _ in range(5):
            status, _ = self.login("wrong")
        self.assertEqual(status, 401)
        status, _ = self.login()
        self.assertEqual(status, 429)

    def test_posts_need_the_page_header(self):
        _, cookie = self.login()
        r, _ = self.request("POST", "/web/api/restart", {}, cookie=cookie, header=False)
        self.assertEqual(r.status, 403)
        self.restarts.assert_not_called()

    def test_watch_api_still_needs_the_token(self):
        _, cookie = self.login()
        r, _ = self.request("GET", "/v1/playlists", cookie=cookie)
        self.assertEqual(r.status, 401)


class ActionsTest(WebTest):

    def setUp(self):
        super().setUp()
        _, self.cookie = self.login()

    def test_picking_playlists_saves_without_a_restart(self):
        r, data = self.request("POST", "/web/api/playlists", {"names": ["Workout", "Chill"]}, cookie=self.cookie)
        self.assertEqual(r.status, 200, data)
        self.assertEqual(tomllib.loads(self.cfg_path.read_text())["playlists"], ["Workout", "Chill"])
        self.assertTrue((self.cfg.music_root / "Chill").is_dir())
        self.restarts.assert_not_called()           # the server applies server.toml itself

    def test_settings_change_is_applied_without_a_restart(self):
        r, data = self.request("POST", "/web/api/playlists", {"names": ["Chill"]}, cookie=self.cookie)
        self.assertEqual(r.status, 200, data)
        time.sleep(2.1)                             # the server checks server.toml every 2 s
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/v1/playlists", headers={"Authorization": f"Bearer {TOKEN}"})
        names = [p["name"] for p in json.loads(conn.getresponse().read())["playlists"]]
        conn.close()
        self.assertEqual(names, ["Chill"])

    def test_log_tail_needs_sign_in_and_returns_last_lines(self):
        r, _ = self.request("GET", "/web/api/logs")
        self.assertEqual(r.status, 401)
        self.cfg.log_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg.log_dir / "server.log").write_text("".join(f"line {i}\n" for i in range(500)))
        r, data = self.request("GET", "/web/api/logs?lines=3", cookie=self.cookie)
        self.assertEqual(r.status, 200, data)
        self.assertEqual(json.loads(data)["lines"], ["line 497", "line 498", "line 499"])

    def test_negative_length_is_refused(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/web/login")
        conn.putheader("X-MinAmp", "1")
        conn.putheader("Content-Length", "-1")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
        conn.close()

    def test_bad_names_are_refused(self):
        for bad in ("../etc", "..", " ..", " .hidden"):
            r, _ = self.request("GET", "/web/api/tracks?name=" + urllib.parse.quote(bad), cookie=self.cookie)
            self.assertEqual(r.status, 400, bad)
        r, _ = self.request("POST", "/web/api/get-song", {"name": "Workout", "id": "x; rm"}, cookie=self.cookie)
        self.assertEqual(r.status, 400)

    def test_invalid_content_length_returns_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/web/login")
        conn.putheader("X-MinAmp", "1")
        conn.putheader("Content-Length", "abc")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()

    def test_bad_encode_setting_is_refused(self):
        r, data = self.request("POST", "/web/api/encode", {"value": "ogg:96"}, cookie=self.cookie)
        self.assertEqual(r.status, 400)
        self.restarts.assert_not_called()


class AddTest(WebTest):

    def setUp(self):
        super().setUp()
        _, self.cookie = self.login()

    def upload(self, filename, data, name="Workout", cookie=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        q = urllib.parse.urlencode({"name": name, "filename": filename})
        h = {"X-MinAmp": "1", "Content-Type": "application/octet-stream"}
        if cookie:
            h["Cookie"] = self.cookie
        conn.request("POST", "/web/api/upload?" + q, body=data, headers=h)
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, json.loads(body)

    def test_upload_lands_in_the_folder(self):
        status, out = self.upload("New Song.m4a", (FIXTURES / "two.m4a").read_bytes())
        self.assertEqual(status, 200, out)
        self.assertTrue((self.cfg.music_root / "Workout" / "New Song.m4a").is_file())
        self.assertEqual([p.name for p in (self.cfg.music_root / "Workout").glob(".upload-*")], [])

    def test_upload_refuses_other_files(self):
        status, _ = self.upload("notes.txt", b"hello")
        self.assertEqual(status, 400)
        status, _ = self.upload("fake.mp3", b"not audio at all" * 100)
        self.assertEqual(status, 400)
        self.assertEqual(sorted(p.name for p in (self.cfg.music_root / "Workout").iterdir()), ["01 One.mp3"])

    def test_upload_needs_a_session(self):
        status, _ = self.upload("x.mp3", (FIXTURES / "one.mp3").read_bytes(), cookie=False)
        self.assertEqual(status, 401)

    def test_new_playlist(self):
        r, data = self.request("POST", "/web/api/new-playlist", {"name": "Strength"}, cookie=self.cookie)
        self.assertEqual(r.status, 200, data)
        self.assertTrue((self.cfg.music_root / "Strength").is_dir())
        self.restarts.assert_not_called()           # no playlists list: every folder is offered anyway
        r, _ = self.request("POST", "/web/api/new-playlist", {"name": "strength"}, cookie=self.cookie)
        self.assertEqual(r.status, 400)

    def test_new_playlist_joins_the_list(self):
        self.cfg_path.write_text(self.cfg_path.read_text() + 'playlists = ["Workout"]\n')
        r, data = self.request("POST", "/web/api/new-playlist", {"name": "Running"}, cookie=self.cookie)
        self.assertEqual(r.status, 200, data)
        self.assertEqual(tomllib.loads(self.cfg_path.read_text())["playlists"], ["Workout", "Running"])
        self.restarts.assert_not_called()


class DisabledTest(WebTest):
    password = ""

    def test_without_a_password_the_api_is_off(self):
        status, _ = self.login("")
        self.assertEqual(status, 503)
        r, _ = self.request("GET", "/", None)
        self.assertEqual(r.status, 200)


if __name__ == "__main__":
    unittest.main()
