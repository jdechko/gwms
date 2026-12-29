"""Summarizes the server log, one sync at a time: tracks fetched, size, speed, failures.

Two speeds: "sending" counts only the time spent sending songs. "overall" runs from the first
song request to the last song sent, so it includes the watch's pauses between songs; it is
the speed you actually wait for.

    scripts/synclog              the last sync
    scripts/synclog --all        one line per sync
    scripts/synclog --log FILE   another log (default: server.log in the configured log folder)

A sync starts at a GET /v1/playlists and ends at the POST /v1/watch/state, or after
10 minutes with no requests. Prints track IDs only, never tags or tokens.
"""
import argparse
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from . import config

LINE = re.compile(r"^(\S+ \S+),\d+ (GET|POST|HEAD) (\S+) (\S+) (\d+) (\d+)ms$")
GAP = timedelta(minutes=10)


def parse(path):
    for raw in Path(path).read_text(errors="replace").splitlines():
        m = LINE.match(raw)
        if m:
            at, method, p, status, size, ms = m.groups()
            if p.startswith("/v1/"):
                yield datetime.strptime(at, "%Y-%m-%d %H:%M:%S"), method, p, status, int(size), int(ms)


def split_syncs(rows):
    syncs, cur = [], []
    for r in rows:
        starts = r[1] == "GET" and r[2] == "/v1/playlists"
        if cur and (r[0] - cur[-1][0] > GAP or (starts and cur[-1][2] != "/v1/playlists")):
            syncs.append(cur)
            cur = []
        cur.append(r)
    if cur:
        syncs.append(cur)
    return syncs


def summarize(rows):
    tracks = [r for r in rows if re.fullmatch(r"/v1/tracks/[0-9a-f]{16}", r[2])]
    ok = [r for r in tracks if r[3] in ("200", "206")]
    art = [r for r in rows if r[2].endswith("/art")]
    state = [r[3] for r in rows if r[2] == "/v1/watch/state"]
    secs = sum(r[5] for r in ok) / 1000
    mb = sum(r[4] for r in ok) / 1e6
    fetched = Counter(r[2] for r in tracks)
    # A log line is written when a request ends; its start is that time minus its duration.
    span = ((ok[-1][0] - (ok[0][0] - timedelta(milliseconds=ok[0][5]))).total_seconds()) if ok else 0
    return {
        "start": rows[0][0], "end": rows[-1][0],
        "playlists": sum(1 for r in rows if r[2].startswith("/v1/playlists/")),
        "tracks_ok": len(ok), "track_ids": sorted({r[2].rsplit("/", 1)[1] for r in ok}),
        "tracks_failed": Counter(r[3] for r in tracks if r[3] not in ("200", "206")),
        "retried": sorted(p.rsplit("/", 1)[1] for p, n in fetched.items() if n > 1),
        "mb": mb, "rate": mb / secs if secs else 0.0, "overall": mb / span if span > 0 else 0.0,
        "art": Counter(r[3] for r in art),
        "auth": Counter(r[3] for r in rows if r[3] in ("401", "429")),
        "errors5xx": Counter(r[3] for r in rows if r[3].startswith("5")),
        "state": state,
    }


def one_line(s):
    mins = (s["end"] - s["start"]).total_seconds() / 60
    return (f"{s['start']:%m-%d %H:%M}  {mins:5.1f} min  tracks {s['tracks_ok']:3d} ({s['mb']:.1f} MB, "
            f"{s['rate']:.2f} MB/s sending, {s['overall']:.2f} overall)  failed {sum(s['tracks_failed'].values())}  art {dict(s['art']) or '-'}  "
            f"auth {dict(s['auth']) or '-'}  state {','.join(s['state']) or 'none'}")


def main():
    ap = argparse.ArgumentParser(description="Summarize syncs from the server log.")
    ap.add_argument("--log", type=Path, help="log file (default: server.log in the configured log folder)")
    ap.add_argument("--all", action="store_true", help="one line per sync")
    args = ap.parse_args()
    log = args.log or config.load(require_token=False).log_dir / "server.log"
    if not Path(log).is_file():
        sys.exit(f"Log file not found: {log}")
    syncs = [summarize(rows) for rows in split_syncs(list(parse(log)))]
    if not syncs:
        print("No requests in the log.")
        return
    if args.all:
        for s in syncs:
            print(one_line(s))
        return
    s = syncs[-1]
    print(one_line(s))
    print(f"  playlist listings: {s['playlists']}")
    print(f"  tracks fetched:    {' '.join(s['track_ids']) or 'none'}")
    if s["retried"]:
        print(f"  fetched twice:     {' '.join(s['retried'])}")
    if s["tracks_failed"]:
        print(f"  track failures:    {dict(s['tracks_failed'])}")
    if s["errors5xx"]:
        print(f"  server errors:     {dict(s['errors5xx'])}")


if __name__ == "__main__":
    main()
