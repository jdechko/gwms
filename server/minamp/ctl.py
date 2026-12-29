"""Control tool for the menu bar app. Every command prints JSON and never prints secrets.

    minamp status                    # server, settings, folders, last watch report
    minamp server start|stop|restart # through launchd (music server and Caddy)
    minamp encoders                  # encode settings to choose from
    minamp music-playlists           # Apple Music playlist names
    minamp tracks NAME               # per song: in Apple Music, in the folder, on the watch
    minamp drift NAME [--remove]     # missing songs; --remove trashes songs no longer in the playlist
    minamp get-song NAME SONG_ID     # copy a song you own from the Music app into the folder
    minamp set-folder PATH           # these three edit server.toml; a running server applies it within seconds
    minamp set-playlists [NAME ...]  # with --all: offer every folder
    minamp set-encode VALUE
    minamp new-playlist NAME         # makes the folder and offers it to the watch
    minamp add-files NAME PATH ...   # copies MP3 and M4A files into the playlist's folder

Errors print {"error": "..."} and exit 1.
"""
import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from . import config as config_mod
from . import secrets_file
from . import drift, encode
from .library import (CONTENT_TYPES, MAIN_PLAYLIST_ID, file_hash, music_folders, playlist_id, read_tags,
                      served_id)

AGENTS = {"server": "local.minamp.server", "caddy": "local.minamp.caddy"}
LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"


class CtlError(Exception):
    pass


# --- launchd -------------------------------------------------------------------

def _domain() -> str:
    return f"gui/{os.getuid()}"


def agent_state(label: str) -> dict:
    r = subprocess.run(["launchctl", "print", f"{_domain()}/{label}"], capture_output=True, text=True)
    if r.returncode != 0:
        return {"loaded": False, "running": False, "pid": None}
    state, pid = "", None
    for line in r.stdout.splitlines():
        line = line.strip()
        if line.startswith("state = "):
            state = line[8:]
        elif line.startswith("pid = "):
            pid = int(line[6:])
    return {"loaded": True, "running": state == "running", "pid": pid}


def _launchctl(*args):
    r = subprocess.run(["launchctl", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise CtlError(f"launchctl {args[0]}: {r.stderr.strip() or r.stdout.strip()}")


def server(action: str) -> dict:
    labels = [AGENTS["caddy"], AGENTS["server"]]
    if action in ("start", "restart"):
        for label in labels:
            st = agent_state(label)
            if not st["loaded"]:
                plist = LAUNCH_AGENTS / f"{label}.plist"
                if not plist.is_file():
                    raise CtlError(f"{plist} is missing; run server/install.sh")
                _launchctl("bootstrap", _domain(), str(plist))
            elif action == "restart" or not st["running"]:
                _launchctl("kickstart", "-k", f"{_domain()}/{label}")
    elif action == "stop":
        for label in reversed(labels):
            if agent_state(label)["loaded"]:
                _launchctl("bootout", f"{_domain()}/{label}")
    else:
        raise CtlError(f"unknown action {action!r}")
    time.sleep(1)
    return {name: agent_state(label) for name, label in AGENTS.items()}


# --- server.toml ---------------------------------------------------------------

def _toml_value(value) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(json.dumps(v) for v in value) + "]"
    return json.dumps(value)


def _bracket_balance(line: str) -> int:
    """Net '[' minus ']' count outside quoted strings and comments on a TOML line."""
    depth, in_str, esc = 0, "", False
    for ch in line:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\" and in_str == '"':
                esc = True
            elif ch == in_str:
                in_str = ""
        elif ch in ('"', "'"):
            in_str = ch
        elif ch == "#":
            break
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
    return depth


def set_toml(path: Path, key: str, value) -> None:
    """Sets (or with value None, removes) a top-level key, keeping the rest of the file and its
    comments. Writes only if the result still parses. Serialized with a file lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        lines = path.read_text().splitlines() if path.is_file() else []
        found, out = False, []
        in_table = False
        skip_depth = 0
        first_table_idx = None
        for line in lines:
            if skip_depth > 0:
                skip_depth += _bracket_balance(line)
                continue
            stripped = line.lstrip()
            if stripped.startswith("[") and not stripped.startswith("[[") or stripped.startswith("[["):
                if not in_table:
                    first_table_idx = len(out)
                in_table = True
            if not in_table and not stripped.startswith("#"):
                bare = line.split("#", 1)[0].strip()
                if bare.replace(" ", "").startswith(key + "="):
                    skip_depth = max(0, _bracket_balance(line))
                    if not found and value is not None:
                        out.append(f"{key} = {_toml_value(value)}")
                    found = True
                    continue
            out.append(line)
        if not found and value is not None:
            new_line = f"{key} = {_toml_value(value)}"
            if first_table_idx is not None:
                out.insert(first_table_idx, new_line)
            else:
                out.append(new_line)
        text = "\n".join(out) + "\n"
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise CtlError(f"server.toml would not parse: {e}")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def set_folder(cfg_path: Path, folder: str) -> dict:
    p = Path(folder).expanduser()
    if not p.is_dir():
        raise CtlError(f"folder not found: {p}")
    home = str(Path.home())
    shown = "~" + str(p)[len(home):] if str(p).startswith(home + "/") else str(p)
    set_toml(cfg_path, "music_root", shown)
    return {"musicRoot": str(p)}


def set_playlists(cfg_path: Path, names, offer_all: bool) -> dict:
    cfg = config_mod.load(cfg_path, require_token=False)
    if offer_all:
        set_toml(cfg_path, "playlists", None)
    else:
        checked, missing = [], []
        for name in names:
            folder = _folder_for(cfg, name)
            if folder != cfg.music_root and not folder.is_dir():
                name = _check_name(name)
                missing.append(cfg.music_root / name)
            checked.append(name)
        for folder in missing:                  # only once every name has passed
            folder.mkdir(parents=True, exist_ok=True)
        set_toml(cfg_path, "playlists", checked)
    return {"playlists": None if offer_all else checked}


def set_encode(cfg_path: Path, value: str) -> dict:
    cfg = config_mod.load(cfg_path, require_token=False)
    try:
        enc = encode.resolve(value, cfg.flame_path, cfg.lame_path)
    except encode.EncodeError as e:
        raise CtlError(str(e))
    set_toml(cfg_path, "encode", value)
    return {"encode": value, "encoder": enc.name if enc else None}


def set_web_password(value: str) -> dict:
    """Saves a new password for the phone page; a running server picks it up by itself."""
    path = secrets_file.default_path()
    try:
        secrets_file.write_password(path, value)
    except ValueError as e:
        raise CtlError(str(e))
    return {"saved": True}


def _existing_name(name: str) -> str:
    """A folder that may already exist: one path component that isn't hidden. Returned as given."""
    if not isinstance(name, str) or not name.strip() or "/" in name or name.strip().startswith("."):
        raise CtlError(f"not a usable playlist name: {name!r}")
    return name


def _check_name(name: str) -> str:
    """The stricter rules for a folder MinAmp is about to create."""
    name = _existing_name(name).strip()
    if name.startswith("-") or "\\" in name or len(name) > 100 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise CtlError(f"not a usable playlist name: {name!r}")
    return name


def new_playlist(cfg_path: Path, name: str) -> dict:
    """Makes a playlist folder and offers it to the watch."""
    name = _check_name(name)
    cfg = config_mod.load(cfg_path, require_token=False)
    if not cfg.music_root.is_dir():
        raise CtlError(f"music folder not found: {cfg.music_root}")
    existing = {p.name.casefold() for p in cfg.music_root.iterdir() if p.is_dir()} | {cfg.music_root.name.casefold()}
    if name.casefold() in existing:
        raise CtlError(f"there is already a playlist called {name}")
    _folder_for(cfg, name).mkdir()
    if cfg.playlists is not None:     # with a list, the new folder must be added to it
        set_toml(cfg_path, "playlists", cfg.playlists + [name])
    return {"name": name}


def unique_path(folder: Path, filename: str) -> Path:
    name = Path(filename).name
    dest = folder / name
    n = 1
    while dest.exists():
        dest = folder / f"{Path(name).stem} {n}{Path(name).suffix}"
        n += 1
    return dest


def add_files(cfg, name: str, paths) -> dict:
    """Copies MP3 and M4A files into a playlist folder; anything else is skipped."""
    folder = _folder_for(cfg, name)
    if not folder.is_dir():
        raise CtlError(f"folder not found: {folder}")
    copied, skipped = [], []
    for p in map(Path, paths):
        if p.is_file() and p.suffix.lower() in CONTENT_TYPES and not p.name.startswith("."):
            dest = unique_path(folder, p.name)
            shutil.copy2(p, dest)
            copied.append(str(dest))
        else:
            skipped.append(str(p))
    return {"copied": copied, "skipped": skipped}


# --- reading the state -----------------------------------------------------------

def encoders(cfg) -> list:
    flame = encode.find_flame(cfg.flame_path)
    lame = encode.find("lame", cfg.lame_path)
    opts = [{"value": "auto", "label": f"Automatic (AAC {encode.AUTO_AAC_KBPS} kbps)", "available": True},
            {"value": "original", "label": "Original files", "available": True}]
    for kbps in (64, 80, 96, 128):
        opts.append({"value": f"aac:{kbps}", "label": f"AAC {kbps} kbps", "available": True})
    for kbps in (64, 80, 96, 128):
        opts.append({"value": f"flame:{kbps}", "label": f"FLAME {kbps} kbps", "available": bool(flame)})
    for q in (5, 7, 9):
        opts.append({"value": f"lame-vbr:{q}", "label": f"LAME VBR V{q} (~{encode.VBR_KBPS[q]} kbps)",
                     "available": bool(lame)})
    for kbps in (96, 128):
        opts.append({"value": f"lame-cbr:{kbps}", "label": f"LAME {kbps} kbps", "available": bool(lame)})
    return opts


def _resolve(cfg):
    try:
        return encode.resolve(cfg.encode, cfg.flame_path, cfg.lame_path), None
    except encode.EncodeError as e:
        return None, str(e)


def _music_files(folder: Path) -> list:
    if not folder.is_dir():
        return []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return sorted((p for p in entries
                   if p.is_file() and p.suffix.lower() in CONTENT_TYPES and not p.name.startswith(".")),
                  key=lambda p: p.name.lower())


def _folders(cfg) -> list:
    """The music folder's own files (named after the folder) and each subfolder."""
    root = cfg.music_root
    if not root.is_dir():
        return []
    subs = music_folders(root)
    out = []
    # The same rule as the library: the main playlist shows when it has songs, when there are no
    # subfolders, or when it is picked by name.
    picked = cfg.playlists is not None and root.name.casefold() in {n.casefold() for n in cfg.playlists}
    root_files = _music_files(root)
    if root_files or not subs or picked:
        out.append({"name": root.name, "path": str(root), "id": MAIN_PLAYLIST_ID, "main": True,
                    "tracks": len(root_files)})
    out += [{"name": p.name, "path": str(p), "id": playlist_id(p.name), "main": False,
             "tracks": len(_music_files(p))} for p in subs]
    return out


def _watch_state(cfg) -> dict | None:
    try:
        return json.loads(cfg.state_file.read_text())
    except (OSError, ValueError):
        return None


def _encoding(cfg) -> int:
    """Songs the server still has to encode, as it last reported."""
    try:
        return int(json.loads((cfg.cache_dir / "progress.json").read_text())["encoding"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def status(cfg) -> dict:
    enc, err = _resolve(cfg)
    picked = None if cfg.playlists is None else {n.casefold() for n in cfg.playlists}
    watch = _watch_state(cfg)
    on_watch = (watch or {}).get("playlists", {})
    folders = []
    for f in _folders(cfg):
        folders.append({"name": f["name"], "main": f["main"], "tracks": f["tracks"],
                        "offered": picked is None or f["name"].casefold() in picked,
                        "onWatch": len(on_watch.get(f["id"], []))})
    server = agent_state(AGENTS["server"])
    return {
        "server": server,
        "caddy": agent_state(AGENTS["caddy"]),
        "musicRoot": str(cfg.music_root),
        "musicRootExists": cfg.music_root.is_dir(),
        "playlists": cfg.playlists,
        "encode": cfg.encode,
        "encoder": enc.name if enc else None,
        "encodeError": err,
        "encoding": _encoding(cfg) if server["running"] else 0,
        "folders": folders,
        "watch": None if watch is None else {k: watch.get(k) for k in ("syncedAt", "receivedAt", "result")},
        "logFile": str(cfg.log_dir / "server.log"),
    }


def logs(cfg, lines: int = 200) -> dict:
    """The last `lines` lines of server.log (at most 1000). Reads only the end of the file.
    The log holds method, path (IDs only), status, size and time, so it is safe to show."""
    lines = max(1, min(1000, lines))
    path = cfg.log_dir / "server.log"
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - lines * 300))      # lines are well under 300 bytes
            data = f.read()
    except OSError:
        return {"lines": [], "file": str(path)}
    text = data.decode("utf-8", errors="replace").splitlines()
    if size > len(data):
        text = text[1:]                              # the first line may be cut off
    return {"lines": text[-lines:], "file": str(path)}


def _folder_for(cfg, name: str) -> Path:
    # A single non-hidden component can't lead out of the music folder. A symlinked playlist
    # folder is the owner's choice (the library serves it), so it isn't resolved here.
    name = _existing_name(name)
    if name.casefold() == cfg.music_root.name.casefold():
        return cfg.music_root
    return cfg.music_root / name


def _hash_cache(cfg) -> dict:
    try:
        return json.loads((cfg.cache_dir / "library.json").read_text())
    except (OSError, ValueError):
        return {}


def tracks(cfg, name: str) -> dict:
    """Each song once, with where it is: the Apple Music playlist, the folder, the watch."""
    folder = _folder_for(cfg, name)
    enc, _ = _resolve(cfg)
    cache = _hash_cache(cfg)
    files = []
    for p in _music_files(folder):
        try:
            st = p.stat()
            entry = cache.get(str(p))
            if entry and entry.get("bytes") == st.st_size and entry.get("mtime") == st.st_mtime:
                digest, kbps, tags = entry["hash"], entry.get("kbps", 0), entry
            else:
                tags = read_tags(p)
                digest, kbps = file_hash(p), tags.get("kbps", 0)
        except OSError:
            continue
        encoded = enc is not None and enc.needed(kbps)
        files.append({"title": tags.get("title") or p.stem, "artist": tags.get("artist", ""),
                      "path": str(p), "id": served_id(digest, enc.name if encoded else None)})

    music_error, songs = None, None
    try:
        songs = drift.read_playlist(name)
    except RuntimeError as e:
        music_error = str(e)

    watch = _watch_state(cfg)
    pid = MAIN_PLAYLIST_ID if folder == cfg.music_root else playlist_id(name)
    on_watch = set((watch or {}).get("playlists", {}).get(pid, []))

    rows = []
    if songs is None:
        rows = [{"title": f["title"], "artist": f["artist"], "inMusic": None, "inFolder": True,
                 "onWatch": f["id"] in on_watch, "file": f["path"]} for f in files]
    else:
        pairs, missing, extra = drift.match(songs, files)
        paired = {id(s): f for s, f in pairs}
        for s in songs:
            f = paired.get(id(s))
            rows.append({"title": s["title"], "artist": s["artist"], "inMusic": True, "inFolder": f is not None,
                         "onWatch": f is not None and f["id"] in on_watch, "file": f["path"] if f else None,
                         "songId": s["id"], "canGet": f is None and s["canGet"]})
        rows += [{"title": f["title"], "artist": f["artist"], "inMusic": False, "inFolder": True,
                  "onWatch": f["id"] in on_watch, "file": f["path"]} for f in extra]
    known = {f["id"] for f in files}
    return {"name": name, "folder": str(folder), "folderExists": folder.is_dir(),
            "musicPlaylist": songs is not None, "musicError": music_error, "songs": rows,
            "otherOnWatch": len(on_watch - known),
            "watch": None if watch is None else {k: watch.get(k) for k in ("syncedAt", "receivedAt", "result")}}


def run_drift(cfg, name: str, remove: bool) -> dict:
    folder = _folder_for(cfg, name)
    if not folder.is_dir():
        raise CtlError(f"folder not found: {folder}")
    try:
        songs = drift.read_playlist(name)
    except RuntimeError as e:
        raise CtlError(f"Music: {e}")
    missing, extra = drift.compare(songs, drift.read_folder(folder))
    if remove and not songs and extra:
        raise CtlError(f"Music returned no songs for {name}, so nothing was moved to the Trash")
    removed = [str(drift.move_to_trash(Path(f["path"]))) for f in extra] if remove else []
    return {"playlist": name, "folder": str(folder), "songs": len(songs), "missing": missing,
            "extra": [f["path"] for f in extra], "removed": removed}


# --- copying a song you own from the Music app -------------------------------------

_SONG_SCRIPT = '''on run argv
  tell application "Music"
    set t to (first track of user playlist (item 1 of argv) whose persistent ID is (item 2 of argv))
    set c to ""
    try
      set c to (cloud status of t) as text
    end try
    set loc to ""
    try
      set loc to POSIX path of ((location of t) as alias)
    end try
    return c & tab & (kind of t) & tab & loc
  end tell
end run'''

_DOWNLOAD_SCRIPT = '''on run argv
  tell application "Music"
    download (first track of user playlist (item 1 of argv) whose persistent ID is (item 2 of argv))
  end tell
end run'''


def _osa(script: str, *args) -> str:
    r = subprocess.run(["osascript", "-e", script, "--", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise CtlError(f"Music: {r.stderr.strip() or 'no answer'}")
    return r.stdout.strip()


def get_song(cfg, name: str, song_id: str, timeout: float = 180.0) -> dict:
    """Copies the Music app's own copy of a song into the playlist's folder, downloading it first
    if it is bought, matched or uploaded. Refuses subscription and protected copies."""
    folder = _folder_for(cfg, name)
    if not folder.is_dir():
        raise CtlError(f"folder not found: {folder}")
    cloud, kind, loc = (_osa(_SONG_SCRIPT, name, song_id).split("\t") + ["", "", ""])[:3]
    if not loc:
        if cloud not in drift.OWN_COPY:
            raise CtlError("This song isn't one you own a copy of, so it can't be copied.")
        _osa(_DOWNLOAD_SCRIPT, name, song_id)
        deadline = time.monotonic() + timeout
        while not loc and time.monotonic() < deadline:
            time.sleep(3)
            cloud, kind, loc = (_osa(_SONG_SCRIPT, name, song_id).split("\t") + ["", "", ""])[:3]
        if not loc:
            raise CtlError("Music is still downloading the song; try again in a minute.")
    src = Path(loc)
    if src.suffix.lower() not in CONTENT_TYPES or "protected" in kind.lower() or "apple music" in kind.lower():
        raise CtlError(f"Music's copy is protected ({kind}), so it can't be copied.")
    dest = unique_path(folder, src.name)
    shutil.copy2(src, dest)
    return {"copied": str(dest)}


# --- command line ------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(prog="minamp", description="Control MinAmp Server; prints JSON.")
    ap.add_argument("--config", type=Path, default=config_mod.DEFAULT_PATH)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("encoders")
    sub.add_parser("music-playlists")
    sub.add_parser("server").add_argument("action", choices=["start", "stop", "restart"])
    sub.add_parser("tracks").add_argument("name")
    d = sub.add_parser("drift")
    d.add_argument("name")
    d.add_argument("--remove", action="store_true")
    g = sub.add_parser("get-song")
    g.add_argument("name")
    g.add_argument("song_id")
    sub.add_parser("set-folder").add_argument("path")
    sp = sub.add_parser("set-playlists")
    sp.add_argument("names", nargs="*")
    sp.add_argument("--all", action="store_true")
    sub.add_parser("set-encode").add_argument("value")
    sub.add_parser("new-playlist").add_argument("name")
    sub.add_parser("set-web-password", help="reads the password from stdin")
    af = sub.add_parser("add-files")
    af.add_argument("name")
    af.add_argument("paths", nargs="+")
    args = ap.parse_args(argv)

    try:
        cfg = config_mod.load(args.config, require_token=False)
        if args.cmd == "status":
            out = status(cfg)
        elif args.cmd == "encoders":
            out = {"encoders": encoders(cfg), "current": cfg.encode}
        elif args.cmd == "music-playlists":
            # One name per line: names can contain commas.
            text = _osa('tell application "Music" to set ns to name of user playlists\n'
                        'set AppleScript\'s text item delimiters to linefeed\nreturn ns as text')
            out = {"playlists": [n for n in text.splitlines() if n.strip()]}
        elif args.cmd == "server":
            out = server(args.action)
        elif args.cmd == "tracks":
            out = tracks(cfg, args.name)
        elif args.cmd == "drift":
            out = run_drift(cfg, args.name, args.remove)
        elif args.cmd == "get-song":
            out = get_song(cfg, args.name, args.song_id)
        elif args.cmd == "set-folder":
            out = set_folder(args.config, args.path)
        elif args.cmd == "set-playlists":
            out = set_playlists(args.config, args.names, args.all)
        elif args.cmd == "set-web-password":
            # From stdin: arguments are visible to every process on the Mac.
            out = set_web_password(sys.stdin.readline().rstrip("\n"))
        elif args.cmd == "new-playlist":
            out = new_playlist(args.config, args.name)
        elif args.cmd == "add-files":
            out = add_files(cfg, args.name, args.paths)
        else:
            out = set_encode(args.config, args.value)
    except (CtlError, config_mod.ConfigError, OSError) as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
