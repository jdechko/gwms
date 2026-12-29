"""The phone page: a mobile version of the menu bar app, served at / by the same server.

Sign-in uses MINAMP_WEB_PASSWORD, separate from the watch's token. A good password sets a
signed cookie for 90 days. The cookie is HMAC-signed with a key derived from the password, so
it survives restarts and changing the password signs every phone out. Wrong passwords count
toward the same kind of lockout as wrong tokens.

Every action calls the same functions as the control tool (minamp/ctl.py). Settings changes
are written to server.toml, which the server applies by itself within seconds. Only the
Restart button restarts it: the reply goes out first and the page waits for the server.
"""
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path

import mutagen

from . import config as config_mod
from . import ctl
from . import secrets_file
from .library import CONTENT_TYPES
from .auth import Guard

COOKIE = "minamp_session"
SESSION_SEC = 90 * 24 * 3600
MAX_BODY = 4096
MAX_UPLOAD = 300 * 1024 * 1024
PAGE = Path(__file__).parent / "web" / "index.html"
SCRIPT = Path(__file__).parent / "web" / "app.js"
ICON = Path(__file__).parent / "web" / "icon.png"
MIN_FREE = 1 << 30          # an upload must leave at least 1 GB free on the Mac


class WebAuth:
    def __init__(self, password: str, clock=time.time, secrets: Path | None = None):
        self.guard = Guard(os.urandom(32).hex())
        self._clock = clock
        self.secrets = secrets          # secrets.env, watched for a new password; None: fixed
        self._mtime = self._stat()
        self._use(password)

    def _use(self, password: str):
        self.enabled = bool(password)
        # Stateless KDF: survives restarts and invalidates all cookies if the password changes,
        # while making offline cracking from a leaked cookie far more expensive.
        self._key = hashlib.scrypt(password.encode("utf-8"), salt=b"minamp-web-session", n=1 << 14, r=8, p=1) \
            if self.enabled else b""
        self.guard.set_token(password or os.urandom(32).hex())

    def _stat(self):
        try:
            return self.secrets.stat().st_mtime_ns if self.secrets else None
        except OSError:
            return None

    def reload(self):
        """Picks up a password changed in secrets.env, by this page or the menu bar app."""
        mtime = self._stat()
        if mtime is None or mtime == self._mtime:
            return
        self._mtime = mtime
        try:
            password = secrets_file.read_password(self.secrets)
        except (OSError, ValueError):
            return
        if not password or len(password) >= config_mod.MIN_WEB_PASSWORD_LENGTH:
            self._use(password)

    def _sign(self, expires: int) -> str:
        return hmac.new(self._key, str(expires).encode(), hashlib.sha256).hexdigest()

    def new_cookie(self) -> str:
        expires = int(self._clock()) + SESSION_SEC
        return f"{expires}.{self._sign(expires)}"

    def valid(self, cookie_header: str) -> bool:
        if not self.enabled:
            return False
        for part in cookie_header.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                expires, _, sig = value.partition(".")
                if expires.isdigit() and int(expires) > self._clock() and \
                        hmac.compare_digest(sig, self._sign(int(expires))):
                    return True
        return False

    def login(self, password: str, client: str) -> str:
        """ "ok", "bad" or "blocked", as Guard.check."""
        if not self.enabled:
            return "bad"
        return self.guard.check("Bearer " + password, client)


def restart_soon():
    """Restarts the server a second after this reply has gone out."""
    label = f"gui/{os.getuid()}/{ctl.AGENTS['server']}"
    subprocess.Popen(["/bin/sh", "-c", 'sleep 1; exec launchctl kickstart -k "$1"', "--", label],
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Icons a phone's browser asks for on its own. Answered here, without signing in, so they aren't
# counted as failed sign-ins against the watch's token.
BROWSER_ICONS = ("/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png")


def handles(path: str) -> bool:
    return path == "/" or path.startswith("/web/") or path in BROWSER_ICONS


def handle(h, cfg_path: Path, auth: WebAuth):
    """Serves one request for the page. h is the server's request handler."""
    path, _, query = h.path.partition("?")
    secure_headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                      "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}

    if path == "/" and h.command in ("GET", "HEAD"):
        body = PAGE.read_bytes()
        return h._send(200, body, "text/html; charset=utf-8",
                       {**secure_headers, "Content-Security-Policy":
                        "default-src 'self'; script-src 'self'; style-src 'unsafe-inline'; "
                        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})
    if (path == "/web/icon.png" or path in BROWSER_ICONS) and h.command in ("GET", "HEAD"):
        return h._send(200, ICON.read_bytes(), "image/png", secure_headers)
    if path in BROWSER_ICONS:
        return h._send(404, b"", "text/plain", secure_headers)
    if path == "/web/app.js" and h.command in ("GET", "HEAD"):
        return h._send(200, SCRIPT.read_bytes(), "text/javascript; charset=utf-8", secure_headers)

    def reply(status, obj, extra=None):
        h._send(status, json.dumps(obj).encode("utf-8"), "application/json", {**secure_headers, **(extra or {})})

    auth.reload()
    if not auth.enabled:
        return reply(503, {"error": f"Set {config_mod.WEB_PASSWORD_ENV} in secrets.env to use this page."})

    if path == "/web/api/upload" and h.command == "POST":
        if not auth.valid(h.headers.get("Cookie", "")):
            return reply(401, {"error": "signed out"})
        if h.headers.get("X-MinAmp") != "1":
            return reply(403, {"error": "missing header"})
        try:
            length = int(h.headers.get("Content-Length", "0") or 0)
            cfg = config_mod.load(cfg_path, require_token=False)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
            out = save_upload(cfg, _name(q.get("name")), q.get("filename", ""), h.rfile, length)
        except (ctl.CtlError, config_mod.ConfigError, ValueError) as e:
            h.close_connection = True       # the unread body can't be reused
            return reply(400, {"error": str(e)})
        return reply(200, out)

    body = {}
    if h.command == "POST":
        # A custom header that a plain form or another site can't send, on top of SameSite=Strict.
        if h.headers.get("X-MinAmp") != "1":
            return reply(403, {"error": "missing header"})
        try:
            length = int(h.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return reply(400, {"error": "invalid Content-Length"})
        if length < 0 or length > MAX_BODY:
            return reply(413, {"error": "body too large"})
        try:
            body = json.loads(h.rfile.read(length) or b"{}") if length else {}
        except ValueError:
            return reply(400, {"error": "invalid JSON"})
        if not isinstance(body, dict):
            return reply(400, {"error": "expected an object"})

    if path == "/web/login" and h.command == "POST":
        result = auth.login(str(body.get("password", "")), h._client())
        if result == "ok":
            cookie = (f"{COOKIE}={auth.new_cookie()}; Max-Age={SESSION_SEC}; Path=/; "
                      "HttpOnly; Secure; SameSite=Strict")
            return reply(200, {"ok": True}, {"Set-Cookie": cookie})
        if result == "blocked":
            return reply(429, {"error": "Too many wrong passwords; wait 10 minutes."})
        return reply(401, {"error": "Wrong password."})

    if path == "/web/logout" and h.command == "POST":
        return reply(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; Secure; "
                                                       "SameSite=Strict"})

    if not auth.valid(h.headers.get("Cookie", "")):
        return reply(401, {"error": "signed out"})

    if path == "/web/api/password" and h.command == "POST":
        # The current password is asked again, and wrong ones count toward the lockout.
        result = auth.login(str(body.get("current", "")), h._client())
        if result == "blocked":
            return reply(429, {"error": "Too many wrong passwords; wait 10 minutes."})
        if result != "ok":
            return reply(400, {"error": "Current password is wrong."})     # 401 would sign the page out
        if not auth.secrets:
            return reply(400, {"error": "The password can't be changed here."})
        try:
            secrets_file.write_password(auth.secrets, str(body.get("new", "")))
        except (OSError, ValueError) as e:
            return reply(400, {"error": str(e)})
        auth.reload()
        cookie = (f"{COOKIE}={auth.new_cookie()}; Max-Age={SESSION_SEC}; Path=/; "
                  "HttpOnly; Secure; SameSite=Strict")
        return reply(200, {"ok": True}, {"Set-Cookie": cookie})

    try:
        cfg = config_mod.load(cfg_path, require_token=False)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        if h.command == "GET" and path == "/web/api/status":
            out = ctl.status(cfg)
        elif h.command == "GET" and path == "/web/api/encoders":
            out = {"encoders": ctl.encoders(cfg), "current": cfg.encode}
        elif h.command == "GET" and path == "/web/api/logs":
            out = ctl.logs(cfg, int(q.get("lines", "200")))
        elif h.command == "GET" and path == "/web/api/tracks":
            out = ctl.tracks(cfg, _name(q.get("name")))
        elif h.command == "POST" and path == "/web/api/drift":
            # Without "remove" this only reports; the page asks before moving files.
            out = ctl.run_drift(cfg, _name(body.get("name")), remove=body.get("remove") is True)
        elif h.command == "POST" and path == "/web/api/get-song":
            out = ctl.get_song(cfg, _name(body.get("name")), _song_id(body.get("id")))
        elif h.command == "POST" and path == "/web/api/playlists":
            names = body.get("names")
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                return reply(400, {"error": "names must be a list"})
            out = ctl.set_playlists(cfg_path, names, offer_all=False)
        elif h.command == "POST" and path == "/web/api/encode":
            out = ctl.set_encode(cfg_path, str(body.get("value", "")))
        elif h.command == "POST" and path == "/web/api/new-playlist":
            out = ctl.new_playlist(cfg_path, str(body.get("name", "")))
        elif h.command == "POST" and path == "/web/api/restart":
            restart_soon()
            out = {"restarted": True}
        else:
            return reply(404, {"error": "not found"})
    except (ctl.CtlError, config_mod.ConfigError, ValueError) as e:
        return reply(400, {"error": str(e)})
    return reply(200, out)


def save_upload(cfg, name: str, filename: str, stream, length: int) -> dict:
    """Saves one uploaded MP3 or M4A into a playlist's folder. It is written to a hidden temporary
    file first, so the server never lists a half-uploaded song."""
    filename = Path(filename).name
    if Path(filename).suffix.lower() not in CONTENT_TYPES or filename.startswith("."):
        raise ValueError(f"{filename or 'that file'}: only MP3 and M4A files can be added")
    if length <= 0 or length > MAX_UPLOAD:
        raise ValueError(f"{filename}: empty or larger than {MAX_UPLOAD // (1024 * 1024)} MB")
    folder = ctl._folder_for(cfg, name)
    if not folder.is_dir():
        raise ValueError(f"folder not found: {folder.name}")
    if shutil.disk_usage(folder).free < length + MIN_FREE:
        raise ValueError(f"{filename}: not enough free space on the Mac")
    fd, tmp = tempfile.mkstemp(prefix=".upload-", suffix=Path(filename).suffix, dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            left = length
            while left > 0:
                chunk = stream.read(min(1 << 20, left))
                if not chunk:
                    raise ValueError(f"{filename}: upload cut off")
                f.write(chunk)
                left -= len(chunk)
        try:
            ok = mutagen.File(tmp) is not None
        except Exception:
            ok = False
        if not ok:
            raise ValueError(f"{filename}: not a playable MP3 or M4A file")
        dest = ctl.unique_path(folder, filename)
        os.replace(tmp, dest)
        tmp = None
    finally:
        if tmp:
            Path(tmp).unlink(missing_ok=True)
    return {"copied": str(dest)}


def _name(value) -> str:
    """A playlist folder name: one path component."""
    try:
        return ctl._existing_name(value)
    except ctl.CtlError:
        raise ValueError("not a playlist name")


def _song_id(value) -> str:
    if not isinstance(value, str) or not value.isalnum() or len(value) > 32:
        raise ValueError("not a song ID")
    return value
