"""HTTP API. Runs on localhost; Caddy in front provides HTTPS.

    GET  /v1/playlists                -> {playlists: [{id, name, trackCount}], encoding}
                                         (encoding: songs still being encoded, not yet listed)
    GET  /v1/playlists/{id}[?offset=N&limit=M]           -> {id, tracks: [{id, title, artist, album, durationSec, bytes, hash, art, format}]}
(Lists are wrapped in an object: Connect IQ only accepts a JSON object at the top level.)
    GET  /v1/tracks/{id}              -> audio file, with Range support
    GET  /v1/tracks/{id}/art[?size=N] -> cover art (JPEG when scaled)
    POST /v1/watch/state              <- {playlists: {id: [trackId]}, syncedAt?, result?}

Every request needs "Authorization: Bearer <MINAMP_TOKEN>". The art request alone may
pass it as ?token= instead, because the watch's image download can't set headers.
Logs hold method, path (IDs only), status, size and time; no names or addresses.
"""
import argparse
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config as config_mod
from . import secrets_file
from . import encode, web
from .auth import Guard
from .library import CONTENT_TYPES, Library

MAX_STATE_BYTES = 64 * 1024
MAX_ART_SIZE = 1024
log = logging.getLogger("minamp")
_STATE_LOCK = threading.Lock()


def setup_logging(log_dir: Path):
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "server.log", maxBytes=1_000_000, backupCount=5)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def valid_state(data) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("playlists"), dict):
        return False
    for pid, tracks in data["playlists"].items():
        if not isinstance(pid, str) or not isinstance(tracks, list) or not all(isinstance(t, str) for t in tracks):
            return False
    if not all(isinstance(data.get(k, ""), str) for k in ("syncedAt", "result")):
        return False
    part, parts = data.get("part", 0), data.get("parts", 1)
    return type(part) is int and type(parts) is int and 0 <= part < parts <= 100


class Reloader:
    """Applies changes to the music folder, playlists and encoding in server.toml without a
    restart, so changing a setting doesn't cut off a sync in progress. Checks the file's
    modification time at most every 2 seconds."""

    def __init__(self, cfg_path, library):
        self.cfg_path, self.library = Path(cfg_path), library
        self._lock = threading.Lock()
        self._checked = 0.0
        self._mtime = self._stat()

    def _stat(self):
        try:
            return self.cfg_path.stat().st_mtime
        except OSError:
            return None

    def check(self):
        with self._lock:
            if time.monotonic() - self._checked < 2:
                return
            self._checked = time.monotonic()
            mtime = self._stat()
            if mtime is None or mtime == self._mtime:
                return
            self._mtime = mtime
            try:
                cfg = config_mod.load(self.cfg_path, require_token=False)
                encoder = encode.resolve(cfg.encode, cfg.flame_path, cfg.lame_path)
            except (config_mod.ConfigError, encode.EncodeError) as e:
                log.warning("server.toml changed but wasn't applied: %s", e)
                return
            self.library.reconfigure(cfg.music_root, cfg.playlists, encoder)
            log.info("settings applied: folder %s, playlists %s, encoding %s", cfg.music_root,
                     "all" if cfg.playlists is None else len(cfg.playlists), encoder.name if encoder else "off")


def listing_version(tracks) -> str:
    """Changes whenever the playlist's track list does, so the watch can tell when a playlist
    changed between the pages it read."""
    return hashlib.sha256(",".join(t["id"] for t in tracks).encode()).hexdigest()[:8]


class StateParts:
    """Joins a report the watch sends in parts (its request bodies are cut off at about 2 KB).
    Parts are indexed by part number so retries don't duplicate track IDs and out-of-order
    delivery still assembles cleanly. A part from another sync starts over."""

    def __init__(self):
        self._lock = threading.Lock()
        self._key = None
        self._parts = {}

    def add(self, data: dict):
        part, parts = data.get("part", 0), data.get("parts", 1)
        if parts == 1:
            return data
        with self._lock:
            key = (data.get("syncedAt", ""), parts)
            if key != self._key:
                self._key, self._parts = key, {}
            self._parts[part] = data["playlists"]
            if len(self._parts) < parts:
                return None
            merged = {}
            for idx in range(parts):
                for pid, ids in self._parts[idx].items():
                    merged.setdefault(pid, []).extend(ids)
            whole = {**data, "playlists": merged}
            self._key, self._parts = None, {}
            return whole


def save_state(path: Path, data: dict):
    record = {"playlists": data["playlists"], "syncedAt": data.get("syncedAt", ""),
              "result": data.get("result", ""), "receivedAt": datetime.now(timezone.utc).isoformat()}
    with _STATE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(record, f, indent=2)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def make_handler(cfg, library: Library, guard: Guard, cfg_path=None):
    cfg_path = cfg_path or config_mod.DEFAULT_PATH
    web_auth = web.WebAuth(cfg.web_password, secrets=cfg.secrets_path)
    state_parts = StateParts()
    reloader = Reloader(cfg_path, library)

    class Handler(BaseHTTPRequestHandler):
        server_version = "MinAmp"
        # A client that stops sending or reading for this long is dropped, so a stalled
        # connection doesn't hold a thread forever. Generous: the watch reads slowly.
        timeout = 120
        sys_version = ""

        # --- plumbing ---------------------------------------------------
        def _client(self) -> str:
            # Behind Caddy on loopback, the real client is the rightmost entry in X-Forwarded-For.
            fwd = self.headers.get("X-Forwarded-For", "")
            if self.client_address[0] in ("127.0.0.1", "::1") and fwd:
                return fwd.split(",")[-1].strip()
            return self.client_address[0]

        def _content_length(self):
            raw = self.headers.get("Content-Length", "0") or "0"
            try:
                return int(raw)
            except ValueError:
                return None

        def _send(self, status, body=b"", ctype="application/json", headers=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            self._bytes = len(body)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj).encode("utf-8"))

        def _error(self, status, message):
            self._json(status, {"error": message})

        def _authorized(self) -> bool:
            authorization = self.headers.get("Authorization", "")
            path, _, query = self.path.partition("?")
            # The watch's image download can't send headers, so art alone also takes ?token=.
            if not authorization and self.command == "GET" and re.fullmatch(r"/v1/tracks/[0-9a-f]{16}/art", path):
                m = re.search(r"(?:^|&)token=([^&]*)", query)
                if m:
                    authorization = "Bearer " + urllib.parse.unquote(m.group(1))
            result = guard.check(authorization, self._client())
            if result == "ok":
                return True
            if result == "blocked":
                self._error(429, "too many failed attempts")
            else:
                self._error(401, "unauthorized")
            return False

        def log_message(self, fmt, *args):
            pass  # replaced by _log_request

        def _log_request(self, started):
            path = self.path.split("?")[0]
            log.info("%s %s %s %s %dms", self.command, path, getattr(self, "_status", "-"),
                     getattr(self, "_bytes", 0), (time.monotonic() - started) * 1000)

        def send_response(self, code, message=None):
            self._status = code
            super().send_response(code, message)

        def _run(self, fn):
            started = time.monotonic()
            try:
                reloader.check()
                if web.handles(self.path.split("?")[0]):
                    web.handle(self, cfg_path, web_auth)
                elif self._authorized():
                    fn()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                log.exception("error handling %s", self.path.split("?")[0])
                if not getattr(self, "_status", None):
                    self._error(500, "server error")
            finally:
                self._log_request(started)

        # --- routes -----------------------------------------------------
        def do_GET(self):
            self._run(self._get)

        def do_HEAD(self):
            self._run(self._get)

        def do_POST(self):
            self._run(self._post)

        def _get(self):
            path, _, query = self.path.partition("?")
            if path == "/v1/playlists":
                pls, pending, failed = library.playlists_snapshot()
                return self._json(200, {"playlists": pls, "encoding": pending, "encodeFailed": failed})
            m = re.fullmatch(r"/v1/playlists/([0-9a-f]{12})", path)
            if m:
                q = urllib.parse.parse_qs(query)
                if "limit" not in q:
                    tracks = library.tracks(m.group(1))
                    if tracks is None:
                        return self._error(404, "no such playlist")
                    return self._json(200, {"id": m.group(1), "tracks": tracks})
                # One page, with only the fields the watch uses: the watch can't take a large reply.
                try:
                    offset = max(0, int(q.get("offset", ["0"])[0]))
                    limit = min(100, max(1, int(q["limit"][0])))
                except ValueError:
                    return self._error(400, "offset and limit must be numbers")
                page = library.tracks_page(m.group(1), offset, limit)
                if page is None:
                    return self._error(404, "no such playlist")
                return self._json(200, page)
            m = re.fullmatch(r"/v1/tracks/([0-9a-f]{16})", path)
            if m:
                return self._audio(m.group(1))
            m = re.fullmatch(r"/v1/tracks/([0-9a-f]{16})/art", path)
            if m:
                return self._art(m.group(1), query)
            self._error(404, "not found")

        def _post(self):
            if self.path.split("?")[0] != "/v1/watch/state":
                return self._error(404, "not found")
            length = self._content_length()
            if length is None:
                return self._error(400, "invalid Content-Length")
            if length <= 0 or length > MAX_STATE_BYTES:
                return self._error(413 if length > 0 else 400, "body missing or too large")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw)
            except ValueError:
                # The report holds only playlist and track IDs, so its start is safe to log.
                log.warning("watch state is not JSON (%s, %d bytes): %r ... %r", self.headers.get("Content-Type", "-"),
                            len(raw), raw[:300], raw[-300:])
                return self._error(400, "invalid JSON")
            if not valid_state(data):
                return self._error(400, "expected {playlists: {id: [trackId]}, syncedAt?, result?}")
            whole = state_parts.add(data)
            if whole is not None:
                save_state(cfg.state_file, whole)
            self._json(200, {"ok": True})

        def _art(self, tid, query):
            m = re.search(r"(?:^|&)size=(\d+)", query)
            size = min(int(m.group(1)), MAX_ART_SIZE) if m else None
            found = library.art(tid, size)
            if found is None:
                return self._error(404, "no art")
            self._send(200, found[0], found[1], {"Cache-Control": "max-age=86400"})

        def _audio(self, tid):
            t = library.track(tid)
            if t is None:
                return self._error(404, "no such track")
            path = Path(t["file"])
            try:
                f = path.open("rb")
            except FileNotFoundError:          # removed since the last scan
                return self._error(404, "no such track")
            with f:
                size = os.fstat(f.fileno()).st_size
                start, end = 0, size - 1
                range_hdr = self.headers.get("Range", "").strip()
                rng = re.fullmatch(r"bytes=(\d*)-(\d*)", range_hdr)
                if range_hdr and (not rng or not (rng.group(1) or rng.group(2))):
                    return self._send(416, headers={"Content-Range": f"bytes */{size}"})
                status = 200
                if rng and (rng.group(1) or rng.group(2)):
                    if rng.group(1):
                        start = int(rng.group(1))
                        if rng.group(2):
                            end = min(int(rng.group(2)), size - 1)
                    else:
                        start = max(0, size - int(rng.group(2)))
                    if start > end or start >= size:
                        return self._send(416, headers={"Content-Range": f"bytes */{size}"})
                    status = 206
                self.send_response(status)
                self.send_header("Content-Type", CONTENT_TYPES[path.suffix.lower()])
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("X-Content-Type-Options", "nosniff")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                self._bytes = end - start + 1
                if self.command == "HEAD":
                    return
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

    Handler.reloader = reloader
    return Handler


def make_server(cfg, library=None, guard=None, cfg_path=None) -> ThreadingHTTPServer:
    library = library or Library(cfg.music_root, cfg.cache_dir)
    guard = guard or Guard(cfg.token)
    return ThreadingHTTPServer((cfg.host, cfg.port), make_handler(cfg, library, guard, cfg_path))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Serve a music folder to a Garmin watch.")
    ap.add_argument("--config", type=Path, default=config_mod.DEFAULT_PATH)
    args = ap.parse_args(argv)
    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as e:
        sys.exit(f"minamp: {e}")
    setup_logging(cfg.log_dir)
    cfg.secrets_path = secrets_file.default_path()
    try:
        encoder = encode.resolve(cfg.encode, cfg.flame_path, cfg.lame_path)
    except encode.EncodeError as e:
        sys.exit(f"minamp: encode setting: {e}")
    log.info("encoding: %s", f"{encoder.name} ({encoder.binary})" if encoder else "off (original files)")
    library = Library(cfg.music_root, cfg.cache_dir, encoder=encoder, playlists=cfg.playlists)
    library.refresh(force=True)
    server = make_server(cfg, library, cfg_path=args.config)
    library.watch_folder(check=server.RequestHandlerClass.reloader.check)
    log.info("started on %s:%d", cfg.host, cfg.port)
    print(f"minamp: serving on {cfg.host}:{cfg.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
