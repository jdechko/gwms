"""The music library: the files in the chosen music folder form the main playlist,
and each subfolder is an extra playlist.

Tags, durations and file hashes are read once and cached in a JSON file. A file is
read again only when its size or modification time changes. Track IDs come from
the file's SHA-256, so they stay the same across renames and restarts.

With an encoder (see encode.py), each song is served as a copy encoded once into
cache_dir/encoded. Background threads do the encoding. Until a song's copy is ready, it is
served from a copy made with an earlier setting if there is one, else it isn't listed yet
(Library.pending counts those). A song whose encoding fails is served as the original. A
copy's ID comes from the file's hash plus the encoder's name, so changing the setting gives
new IDs and the watch replaces its copies as they become ready.
"""
import logging
import os
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

log = logging.getLogger("minamp")

CONTENT_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4"}
# afconvert, FLAME and LAME each use one core, so a few run side by side.
ENCODE_WORKERS = max(1, min(4, (os.cpu_count() or 2) // 2))
ID_LENGTH = 16


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def served_id(digest: str, encoder_name=None) -> str:
    """The track ID the watch sees: from the file's hash, plus the encoder for an encoded copy."""
    if not encoder_name:
        return digest[:ID_LENGTH]
    return hashlib.sha256(f"{digest}:{encoder_name}".encode()).hexdigest()[:ID_LENGTH]


def _list_dir(folder: Path) -> list:
    """The folder's entries; empty if it can't be read or was removed mid-scan."""
    try:
        return list(folder.iterdir())
    except OSError as e:
        log.warning("can't read %s: %s", folder, e.strerror or e)
        return []


def music_folders(root: Path) -> list:
    """The playlist subfolders of the music folder, in the order the watch and the apps show
    them. Folders starting with a dot are hidden."""
    if not root.is_dir():
        return []
    return sorted((p for p in _list_dir(root) if p.is_dir() and not p.name.startswith(".")),
                  key=lambda p: p.name.lower())


def playlist_id(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


# Fixed ID for the files directly in the music folder, so choosing another folder
# keeps the watch's playlist and only the difference transfers.
MAIN_PLAYLIST_ID = playlist_id("\0main")


def _first(tags, key):
    if not tags:
        return ""
    v = tags.get(key)
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v or "").strip()


def read_tags(path: Path) -> dict:
    """Title, artist, album and duration. Falls back to the file name for the title."""
    import mutagen

    info = {"title": "", "artist": "", "album": "", "durationSec": 0, "kbps": 0}
    try:
        f = mutagen.File(path, easy=True)
    except Exception:
        f = None
    if f is not None:
        info["title"] = _first(f.tags, "title")
        info["artist"] = _first(f.tags, "artist")
        info["album"] = _first(f.tags, "album")
        if f.info and getattr(f.info, "bitrate", None):
            info["kbps"] = int(f.info.bitrate // 1000)
        if f.info and getattr(f.info, "length", None):
            info["durationSec"] = int(round(f.info.length))
    if not info["title"]:
        info["title"] = re.sub(r"^\d+[\s.\-_]+", "", path.stem).strip() or path.stem
    return info


def art_id(path: Path) -> str:
    """Short hash of the embedded cover, so tracks sharing a cover share one copy on the watch.
    Empty when the file has no cover."""
    found = read_art(path)
    return hashlib.sha256(found[0]).hexdigest()[:12] if found else ""


def read_art(path: Path):
    """Embedded cover art as (bytes, mime type), or None."""
    import mutagen
    import mutagen.mp4

    try:
        f = mutagen.File(path)
    except Exception:
        return None
    if f is None or f.tags is None:
        return None
    if path.suffix.lower() == ".mp3":
        pics = f.tags.getall("APIC") if hasattr(f.tags, "getall") else []
        if pics:
            return pics[0].data, pics[0].mime or "image/jpeg"
    else:
        covers = f.tags.get("covr") or []
        if covers:
            c = covers[0]
            png = getattr(c, "imageformat", None) == mutagen.mp4.MP4Cover.FORMAT_PNG
            return bytes(c), "image/png" if png else "image/jpeg"
    return None


def _listing_version(tracks) -> str:
    return hashlib.sha256(",".join(t["id"] for t in tracks).encode()).hexdigest()[:8]


class Library:
    def __init__(self, root: Path, cache_dir: Path, min_interval: float = 5.0, encoder=None, playlists=None):
        self.root = Path(root)
        # Folder names offered to the watch (the music folder's own name for its loose files).
        # None offers every folder.
        self.picked = None if playlists is None else {n.casefold() for n in playlists}
        self.encoder = encoder
        self.encoded_dir = Path(cache_dir) / "encoded"
        self._queue = []                    # [(source path, encoded path, encoder)] waiting to encode
        self._queued = set()
        self._failed = set()                # encoded paths that failed; not retried until restart
        self._active = 0                    # encoder threads running
        self.pending = 0                    # songs not listed yet: waiting for their first copy
        self.failed = 0                     # songs served as the original because encoding failed
        self._progress = None               # the count last written to progress.json
        self.cache_dir = Path(cache_dir)
        self.cache_file = self.cache_dir / "library.json"
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()  # one scan at a time
        self._gen = 0                       # bumped when settings change
        self._last_scan = 0.0
        self._files = self._load_cache()    # path -> entry
        self._playlists = {}                # playlist id -> {"name", "tracks": [entry], "version": str}
        self._by_id = {}                    # track id -> entry

    def _load_cache(self) -> dict:
        try:
            return json.loads(self.cache_file.read_text())
        except (OSError, ValueError):
            return {}

    def _save_cache(self, files: dict):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".library-", suffix=".tmp", dir=self.cache_dir)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(files, f)
            tmp.replace(self.cache_file)
        finally:
            tmp.unlink(missing_ok=True)

    def refresh(self, force: bool = False):
        """Rescans the folders, at most once per min_interval unless forced.

        New or changed files are hashed without holding the library lock, so requests keep
        being answered during a long scan. While another scan runs, an unforced call returns at
        once and the current listing is used."""
        with self._lock:
            if not force and time.monotonic() - self._last_scan < self.min_interval:
                return
        if not self._scan_lock.acquire(blocking=force):
            return
        try:
            self._scan()
        finally:
            self._scan_lock.release()

    def _index_encoded(self) -> dict:
        """Index existing encoded files by short hash prefix once per scan (avoids O(N^2) globs)."""
        index = {}
        if not self.encoded_dir.is_dir():
            return index
        for f in sorted(_list_dir(self.encoded_dir), key=lambda p: p.name):
            if f.suffix.lower() in CONTENT_TYPES and f.is_file():
                short = f.stem.partition("-")[0]
                index.setdefault(short, []).append(f)
        return index

    def _scan(self):
        for _ in range(4):
            with self._lock:
                root, picked, cached, gen = self.root, self.picked, dict(self._files), self._gen

            # 1. Without the lock: list the folders, index encoded cache, and read new/changed files.
            # Folders that aren't offered are read too, so their encoded copies stay in the cache and
            # turning a playlist off and on again doesn't encode it all over again.
            files, changed, known, found = {}, False, set(), []
            subs = music_folders(root)
            for folder in ([root] if root.is_dir() else []) + subs:
                offered = picked is None or folder.name.casefold() in picked
                songs = []
                for p in sorted(_list_dir(folder), key=lambda x: x.name.lower()):
                    if p.name.startswith(".") or p.suffix.lower() not in CONTENT_TYPES:
                        continue
                    # One unreadable file (no permission, an iCloud placeholder, removed mid-scan)
                    # is skipped, not allowed to fail the whole scan.
                    try:
                        if not p.is_file():
                            continue
                        st = p.stat()
                        entry = cached.get(str(p))
                        if not entry or entry["bytes"] != st.st_size or entry["mtime"] != st.st_mtime:
                            digest = file_hash(p)
                            entry = {"id": digest[:ID_LENGTH], "hash": digest, "bytes": st.st_size,
                                     "mtime": st.st_mtime, **read_tags(p), "art": art_id(p)}
                            changed = True
                        elif "art" not in entry or "kbps" not in entry:   # cache from an older version
                            entry = {**entry, **read_tags(p), "art": art_id(p)}
                            changed = True
                    except OSError as e:
                        log.warning("skipping %s: %s", p.name, e.strerror or e)
                        continue
                    files[str(p)] = entry
                    known.add(entry["hash"][:ID_LENGTH])
                    songs.append((p, entry))
                found.append((folder, offered, songs))

            encoded_index = self._index_encoded()

            # 2. With the lock: choose what to serve, queue encodes, and swap in the new listing.
            save_snapshot = None
            cleanup = None
            with self._lock:
                if gen != self._gen:
                    # Settings changed mid-scan; discard this stale snapshot and rescan.
                    continue
                playlists, by_id, expected, pending, failed = {}, {}, set(), 0, 0
                offered_subs = any(off for f, off, _ in found if f != root)
                for folder, offered, songs in found:
                    if not offered:
                        continue
                    tracks = []
                    for p, entry in songs:
                        try:
                            served = self._served(p, entry, expected, encoded_index)
                        except OSError as e:
                            log.warning("skipping %s: %s", p.name, e.strerror or e)
                            continue
                        if served is None:
                            pending += 1
                            continue
                        if served.get("encodeFailed"):
                            failed += 1
                        tracks.append(served)
                        by_id.setdefault(served["id"], served)
                    # The chosen folder's own files are the main playlist; each subfolder is another.
                    if folder == root:
                        if tracks or not offered_subs or picked is not None:
                            playlists[MAIN_PLAYLIST_ID] = {
                                "name": folder.name, "tracks": tracks, "version": _listing_version(tracks)
                            }
                    else:
                        playlists[playlist_id(folder.name)] = {
                            "name": folder.name, "tracks": tracks, "version": _listing_version(tracks)
                        }
                if changed or files.keys() != self._files.keys():
                    self._files = files
                    save_snapshot = dict(files)
                self._playlists, self._by_id = playlists, by_id
                self._last_scan = time.monotonic()
                self.pending, self.failed = pending, failed
                if self._queue:
                    self._start_workers()
                elif self._active == 0:
                    cleanup = (expected, known, self.encoder.name if self.encoder else None)

            # 3. Without the lock: persist cache and prune unused files.
            self._save_progress()
            if save_snapshot is not None:
                self._save_cache(save_snapshot)
            if cleanup is not None:
                self._remove_unused(*cleanup)
            return

    def watch_folder(self, interval: float = 30.0, check=None):
        """Rescans every `interval` seconds in a background thread, so songs added to the folder
        are encoded right away rather than when the watch next asks for them.

        `check` applies changed settings. It runs every couple of seconds, so a change made in
        the menu bar app starts encoding without waiting for a request."""
        def loop():
            while True:
                time.sleep(min(2.0, interval))
                try:
                    if check:
                        check()
                    # _last_scan is 0 after a settings change or a finished encode.
                    if time.monotonic() - self._last_scan >= interval:
                        self.refresh()
                except Exception:
                    log.exception("background scan failed")
        threading.Thread(target=loop, name="folder-scan", daemon=True).start()

    def reconfigure(self, root, playlists, encoder):
        """Applies changed settings without a restart. The next request rescans."""
        with self._lock:
            self.root = Path(root)
            self.picked = None if playlists is None else {n.casefold() for n in playlists}
            if (encoder and encoder.name) != (self.encoder and self.encoder.name):
                self.encoder = encoder
                self._queue.clear()
                self._queued.clear()
                self._failed.clear()
            self._gen += 1
            self._last_scan = 0.0

    # --- encoding --------------------------------------------------------------

    def _served(self, path: Path, entry: dict, expected: set, encoded_index: dict):
        """The track as served: the original or an encoded copy. While its copy for the current
        setting is being made, a copy from an earlier setting stands in, so the watch keeps the
        song meanwhile. None when there is no copy yet."""
        base = {**entry, "path": str(path), "file": str(path)}
        if self.encoder is None or not self.encoder.needed(entry.get("kbps")):
            return base
        out = self.encoded_dir / f"{entry['hash'][:ID_LENGTH]}-{self.encoder.name}{self.encoder.suffix}"
        expected.add(out)
        if out.is_file():
            return self._copy(base, entry, out, self.encoder.name)
        if out in self._failed:
            return {**base, "encodeFailed": True}
        if out not in self._queued:
            self._queue.append((path, out, self.encoder))
            self._queued.add(out)
        older = self._older_copy(entry["hash"], out, encoded_index)
        if older is None:
            return None
        expected.add(older)
        return self._copy(base, entry, older, older.stem[ID_LENGTH + 1:])

    def _copy(self, base, entry, f: Path, encoder_name: str):
        return {**base, "id": served_id(entry["hash"], encoder_name), "bytes": f.stat().st_size, "file": str(f)}

    def _older_copy(self, digest: str, out: Path, encoded_index: dict):
        """A finished copy of this song made with another setting, or None."""
        for f in encoded_index.get(digest[:ID_LENGTH], ()):
            if f != out and f.is_file():
                return f
        return None

    def _start_workers(self):
        """Called with the lock held. A worker leaves only once it finds the queue empty under
        the lock, so a song queued after that always gets a new worker."""
        while self._active < min(ENCODE_WORKERS, len(self._queue)):
            self._active += 1
            threading.Thread(target=self._encode_all, name="encoder", daemon=True).start()

    def _encode_all(self):
        while True:
            with self._lock:
                if not self._queue:
                    self._active -= 1
                    return
                src, out, encoder = self._queue.pop(0)
            started = time.monotonic()
            try:
                encoder.encode(src, out)
                log.info("encoded %s (%s, %.1fs)", out.name, encoder.name, time.monotonic() - started)
            except Exception as e:
                log.warning("encoding %s failed: %s", out.name, e)
                with self._lock:
                    self._failed.add(out)
            with self._lock:
                self._queued.discard(out)
                self._last_scan = 0.0       # list the new copy on the next request
            self._save_progress()

    def _save_progress(self):
        """Writes how many songs are waiting to be encoded, for the apps (ctl.status)."""
        with self._lock:
            count = len(self._queued)
            if count == self._progress:
                return
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = self.cache_dir / ".progress.tmp"
                tmp.write_text(json.dumps({"encoding": count}))
                tmp.replace(self.cache_dir / "progress.json")
                self._progress = count
            except OSError as e:
                log.warning("can't save encoding progress: %s", e.strerror or e)

    def _remove_unused(self, expected: set, known: set, current: str | None):
        """Deletes encoded and art copies no song needs any more: songs removed from the music
        folder, and copies made with an earlier setting. Copies of songs in folders that aren't
        offered right now are kept when encoding is active."""
        if self.encoded_dir.is_dir():
            for f in [*self.encoded_dir.glob("*.mp3"), *self.encoded_dir.glob("*.m4a")]:
                if f in expected:
                    continue
                short, _, name = f.stem.partition("-")
                if current is None or name != current or short not in known:
                    f.unlink(missing_ok=True)
            for d in self.encoded_dir.glob("tmp*"):      # left by an encode the server was stopped during
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)
        art_dir = self.cache_dir / "art"
        if art_dir.is_dir():
            for f in art_dir.glob("*.jpg"):
                short = f.stem.partition("-")[0]
                if short not in known:
                    f.unlink(missing_ok=True)

    def wait_for_encoding(self, timeout: float = 60.0):
        """Blocks until the encoder is idle (for tests and the command line)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.refresh(force=True)
            with self._lock:
                idle = not self._queue and self._active == 0
            if idle:
                self.refresh(force=True)
                return
            time.sleep(0.05)

    # --- queries -----------------------------------------------------------------

    def playlists_snapshot(self) -> tuple:
        """Consistent (playlists, pending, failed) snapshot under the lock."""
        self.refresh()
        with self._lock:
            pls = [{"id": pid, "name": p["name"], "trackCount": len(p["tracks"])}
                   for pid, p in self._playlists.items()]
            return pls, self.pending, self.failed

    def playlists(self) -> list:
        return self.playlists_snapshot()[0]

    def tracks(self, pid: str):
        self.refresh()
        with self._lock:
            p = self._playlists.get(pid)
            raw_tracks = list(p["tracks"]) if p is not None else None
        if raw_tracks is None:
            return None
        keys = ("id", "title", "artist", "album", "durationSec", "bytes", "hash", "art")
        return [{**{k: t[k] for k in keys}, "format": Path(t["file"]).suffix[1:].lower()} for t in raw_tracks]

    def tracks_page(self, pid: str, offset: int, limit: int):
        """One page of tracks for the watch, slicing before copying dicts and reusing cached version."""
        self.refresh()
        with self._lock:
            p = self._playlists.get(pid)
            if p is None:
                return None
            total = len(p["tracks"])
            version = p["version"]
            sliced = p["tracks"][offset:offset + limit]
        keys = ("id", "title", "artist", "album", "bytes", "art")
        page = [{**{k: t[k] for k in keys}, "format": Path(t["file"]).suffix[1:].lower()} for t in sliced]
        nxt = offset + limit if offset + limit < total else None
        return {"id": pid, "tracks": page, "total": total, "next": nxt, "version": version}

    def track(self, tid: str):
        """The track entry, or None. "file" is what to serve, "path" the original."""
        with self._lock:
            hit = self._by_id.get(tid)
        if hit is not None:
            return hit
        self.refresh()
        with self._lock:
            return self._by_id.get(tid)

    def art(self, tid: str, size=None):
        """Cover art for a track as (bytes, mime), optionally scaled to fit size x size (JPEG)."""
        t = self.track(tid)
        if t is None:
            return None
        found = read_art(Path(t["path"]))
        if found is None or not size:
            return found
        out = self.cache_dir / "art" / f"{t['hash'][:ID_LENGTH]}-{size}.jpg"
        if not out.is_file():
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(suffix=".img", dir=out.parent, delete=False) as src:
                src.write(found[0])
            tmp = out.with_name(f".{out.name}.{threading.get_ident()}.jpg")
            try:
                # Written beside the final name, then moved into place, so a request at the same
                # time never reads a half-written image.
                subprocess.run(["sips", "-Z", str(size), "-s", "format", "jpeg", src.name, "--out", str(tmp)],
                               check=True, capture_output=True)
                tmp.replace(out)
            finally:
                Path(src.name).unlink(missing_ok=True)
                tmp.unlink(missing_ok=True)
        return out.read_bytes(), "image/jpeg"
