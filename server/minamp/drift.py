"""Drift check: compare an Apple Music playlist with its folder on the server.

    minamp-drift Workout            # report songs missing from the folder and extra files
    minamp-drift Workout --remove   # also move the extra files to the Trash
    minamp-drift Workout --folder ~/Music/Other   # compare with another folder

Songs are matched on title and artist read from the tags, ignoring case, accents,
punctuation, "feat." credits and remaster/edit notes. The tool never fetches or
converts music: it only tells you what to add, and removes files only with --remove.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

from . import config as config_mod
from .library import CONTENT_TYPES, read_tags

# Parenthesised or dashed notes that don't change which song it is.
_NOTE = r"(feat\.?|ft\.?|featuring|with|remaster(ed)?|\d{4} remaster|single edit|radio edit|edit|explicit|clean)"
_PAREN = re.compile(r"\s*[\(\[][^\)\]]*\b" + _NOTE + r"\b[^\)\]]*[\)\]]", re.I)
_DASH = re.compile(r"\s+-\s+[^-]*\b" + _NOTE + r"\b.*$", re.I)
_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.I)


def normalize(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = _PAREN.sub("", s)
    s = _DASH.sub("", s)
    s = _FEAT.sub("", s)
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _artists_match(a: str, b: str) -> bool:
    a, b = normalize(a), normalize(b)
    return not a or not b or a == b or a in b or b in a


def match(playlist: list, folder: list):
    """Pairs playlist songs with folder files.

    Returns (pairs, missing, extra): [(song, file)], songs with no file, files not in the playlist.
    """
    by_title = {}               # normalized title -> indexes of folder files, in folder order
    for i, f in enumerate(folder):
        by_title.setdefault(normalize(f["title"]), []).append(i)
    used, pairs, missing = set(), [], []
    for song in playlist:
        hit = next((i for i in by_title.get(normalize(song["title"]), [])
                    if i not in used and _artists_match(song.get("artist", ""), folder[i].get("artist", ""))), None)
        if hit is None:
            missing.append(song)
        else:
            used.add(hit)
            pairs.append((song, folder[hit]))
    return pairs, missing, [f for i, f in enumerate(folder) if i not in used]


def compare(playlist: list, folder: list):
    """playlist: [{title, artist}] from Apple Music. folder: [{title, artist, path}].

    Returns (missing, extra): playlist songs with no file, and files not in the playlist.
    """
    _, missing, extra = match(playlist, folder)
    return missing, extra


# Reads the whole playlist in a few requests: asking Music about each song in turn can take
# minutes. Prints one line per song (artist, title, persistent ID, cloud status), then
# "--files--" and one line per downloaded song (persistent ID, file path).
_TRACKS_SCRIPT = '''on run argv
  tell application "Music"
    set p to user playlist (item 1 of argv)
    set {ars, nms, ids, cs} to {artist, name, persistent ID, cloud status} of every track of p
    set fids to {}
    set locs to {}
    try
      set {fids, locs} to {persistent ID, location} of every file track of p
    end try
    set out to ""
    repeat with i from 1 to count of ids
      set c to ""
      try
        set c to (item i of cs) as text
      end try
      set out to out & (item i of ars) & tab & (item i of nms) & tab & (item i of ids) & tab & c & linefeed
    end repeat
    set out to out & "--files--" & linefeed
    repeat with i from 1 to count of fids
      set loc to ""
      try
        set loc to POSIX path of (item i of locs)
      end try
      set out to out & (item i of fids) & tab & loc & linefeed
    end repeat
    return out
  end tell
end run'''

# Cloud states whose download is the user's own copy (bought, matched or uploaded), never a
# subscription copy.
OWN_COPY = {"purchased", "matched", "uploaded"}


def read_playlist(name: str) -> list:
    """Every song in an Apple Music playlist, via the Music app: artist, title, id, cloud, file."""
    r = subprocess.run(["osascript", "-e", _TRACKS_SCRIPT, name], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "could not read the playlist from Music")
    songs, files, in_files = [], {}, False
    for line in r.stdout.splitlines():
        if line == "--files--":
            in_files = True
        elif in_files and line.strip():
            pid, _, loc = line.partition("\t")
            files[pid] = loc
        elif line.strip():
            artist, title, pid, cloud = (line.split("\t") + [""] * 4)[:4]
            songs.append({"artist": artist, "title": title, "id": pid, "cloud": cloud})
    for song in songs:
        song["file"] = files.get(song["id"], "")
        song["canGet"] = can_get(song["cloud"], song["file"])
    return songs


def can_get(cloud: str, file: str) -> bool:
    """Whether the Music app holds (or can download) a copy we may put in the folder."""
    if file:
        return Path(file).suffix.lower() in CONTENT_TYPES
    return cloud in OWN_COPY


def read_folder(folder: Path) -> list:
    files = sorted(p for p in folder.iterdir()
                   if p.is_file() and p.suffix.lower() in CONTENT_TYPES and not p.name.startswith("."))
    return [{**read_tags(p), "path": str(p)} for p in files]


def move_to_trash(path: Path) -> Path:
    trash = Path.home() / ".Trash"
    dest = trash / path.name
    n = 1
    while dest.exists():
        dest = trash / f"{path.stem} {n}{path.suffix}"
        n += 1
    shutil.move(str(path), dest)
    return dest


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare an Apple Music playlist with its MinAmp music folder.")
    ap.add_argument("playlist", help="Apple Music playlist name")
    ap.add_argument("--folder", type=Path, help="folder to compare (default: the music folder from server.toml)")
    ap.add_argument("--remove", action="store_true", help="move files not in the playlist to the Trash")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--config", type=Path, default=config_mod.DEFAULT_PATH)
    args = ap.parse_args(argv)

    folder = args.folder
    if folder is None:
        cfg = config_mod.load(args.config, require_token=False)
        folder = cfg.music_root
    folder = folder.expanduser()
    if not folder.is_dir():
        sys.exit(f"Folder not found: {folder}")
    try:
        songs = read_playlist(args.playlist)
    except RuntimeError as e:
        sys.exit(f"Music: {e}")

    missing, extra = compare(songs, read_folder(folder))
    removed = [str(move_to_trash(Path(f["path"]))) for f in extra] if args.remove else []

    if args.json:
        print(json.dumps({"playlist": args.playlist, "folder": str(folder), "songs": len(songs),
                          "missing": missing, "extra": [f["path"] for f in extra], "removed": removed}, indent=2))
        return
    print(f"{args.playlist}: {len(songs)} songs in Music, {len(missing)} missing from the folder, "
          f"{len(extra)} extra file(s).")
    if missing:
        print("\nMissing (add these to the folder):")
        for s in missing:
            print(f"  {s['artist']} - {s['title']}")
    if extra:
        print("\nNot in the playlist" + (" (moved to Trash):" if args.remove else " (use --remove to trash):"))
        for f in extra:
            print(f"  {Path(f['path']).name}")


if __name__ == "__main__":
    main()
