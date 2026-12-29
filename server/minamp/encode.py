"""Re-encoding for the watch: smaller files sync faster and take less storage.

The music folder is never changed. Each song is encoded once into the cache and
served in place of the original. The "encode" setting picks how:

    auto          AAC at 80 kbps (Apple's encoder through afconvert, on every Mac)
    original      no re-encoding
    aac:<kbps>    AAC (m4a) at about this bitrate, e.g. aac:96
    flame:<kbps>  FLAME constant bitrate, e.g. flame:80
    lame-vbr:<q>  LAME variable bitrate at quality 0 (best) to 9, e.g. lame-vbr:7
    lame-cbr:<kbps>  LAME constant bitrate

FLAME (github.com/marcoarment/flame) is a LAME build tuned for 64-128 kbps; its
command-line encoder takes the same arguments as LAME. install.sh --with-flame builds it.
"""
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent
FLAME_BUILT = SERVER_DIR / "tools" / "flame"
AFCONVERT = "/usr/bin/afconvert"
AUTO_AAC_KBPS = 80
# launchd gives jobs a minimal PATH, so the usual Homebrew folders are searched too.
SEARCH_DIRS = ["/opt/homebrew/bin", "/usr/local/bin"]
# Approximate average bitrate of each LAME VBR quality level, for the "already small enough" check.
VBR_KBPS = {0: 245, 1: 225, 2: 190, 3: 175, 4: 165, 5: 130, 6: 115, 7: 100, 8: 85, 9: 65}
TAGS = ("title", "artist", "album", "albumartist", "tracknumber", "discnumber", "genre", "date")
_SECRET_ENVS = ("MINAMP_TOKEN", "MINAMP_WEB_PASSWORD", "CF_API_TOKEN")


class EncodeError(Exception):
    pass


@dataclass
class Encoder:
    name: str          # goes into cache file names and track IDs, e.g. "flame-cbr96"
    binary: str
    args: list
    target_kbps: int
    suffix: str = ".mp3"   # ".m4a" for AAC

    def needed(self, kbps) -> bool:
        """False for an mp3 or m4a that is already about this size or smaller: re-encoding it
        would only lose quality."""
        return not kbps or kbps > self.target_kbps + 32

    def encode(self, src: Path, dst: Path):
        """Encodes src into dst and copies the tags. AAC goes straight through afconvert; for
        mp3, afconvert decodes to WAV and LAME or FLAME encodes."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        src_path = str(Path(src).resolve())
        with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
            out = Path(tmp) / ("out" + self.suffix)
            if self.suffix == ".m4a":
                _run([self.binary, "-f", "m4af", "-d", "aac", *self.args, src_path, str(out)])
            else:
                wav = Path(tmp) / "in.wav"
                _run([AFCONVERT, "-f", "WAVE", "-d", "LEI16", src_path, str(wav)])
                _run([self.binary, "--quiet", *self.args, str(wav), str(out)])
            copy_tags(src, out)
            out.replace(dst)


def _run(cmd):
    env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENVS}
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise EncodeError(f"{Path(cmd[0]).name} failed: {r.stderr.strip()[:200]}")


def copy_tags(src: Path, dst: Path):
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.easymp4 import EasyMP4

    try:
        src_file = mutagen.File(src, easy=True)
        tags = (src_file.tags or {}) if src_file else {}
    except Exception:
        tags = {}
    if dst.suffix.lower() == ".m4a":
        f = EasyMP4(dst)
        for key in TAGS:
            if key in tags and tags[key]:
                try:
                    f[key] = [str(v) for v in tags[key]]
                except (KeyError, ValueError):
                    pass
        f.save()
        return
    out = EasyID3()
    for key in TAGS:
        if key in tags and tags[key]:
            try:
                out[key] = [str(v) for v in tags[key]]
            except (KeyError, ValueError):
                pass
    out.save(dst)


def find(name: str, configured: str = "") -> str:
    """The configured path if given, else `name` in the Homebrew folders or on PATH."""
    if configured:
        p = Path(os.path.expanduser(configured))
        return str(p) if os.access(p, os.X_OK) else ""
    for d in SEARCH_DIRS:
        p = Path(d) / name
        if os.access(p, os.X_OK):
            return str(p)
    return shutil.which(name) or ""


def find_flame(configured: str = "") -> str:
    """FLAME: the configured path, else the copy install.sh builds, else "flame" on PATH."""
    if configured:
        return find("flame", configured)
    return str(FLAME_BUILT) if os.access(FLAME_BUILT, os.X_OK) else find("flame")


def resolve(setting: str, flame_path: str = "", lame_path: str = ""):
    """The Encoder for the "encode" setting, or None to serve the original files.
    Raises EncodeError for an unknown setting or a missing encoder it names."""
    setting = (setting or "auto").strip().lower()
    flame = find_flame(flame_path)
    lame = find("lame", lame_path)

    if setting == "original":
        return None
    if setting == "auto":
        return _aac(AUTO_AAC_KBPS)
    m = re.fullmatch(r"aac:(\d+)", setting)
    if m:
        kbps = int(m.group(1))
        if not 32 <= kbps <= 320:
            raise EncodeError(f"bitrate {kbps} is outside 32-320 kbps")
        return _aac(kbps)
    m = re.fullmatch(r"(flame|lame-cbr):(\d+)", setting)
    if m:
        kbps = int(m.group(2))
        if not 32 <= kbps <= 320:
            raise EncodeError(f"bitrate {kbps} is outside 32-320 kbps")
        binary = flame if m.group(1) == "flame" else lame
        if not binary:
            raise EncodeError(f"{m.group(1).split('-')[0].upper()} is not installed")
        return _flame(binary, kbps) if m.group(1) == "flame" else \
            Encoder(f"lame-cbr{kbps}", binary, ["--cbr", "-b", str(kbps)], kbps)
    m = re.fullmatch(r"lame-vbr:(\d)", setting)
    if m:
        if not lame:
            raise EncodeError("LAME is not installed")
        return _lame_vbr(lame, int(m.group(1)))
    raise EncodeError(f"unknown encode setting {setting!r}; use auto, original, aac:<kbps>, flame:<kbps>, "
                      "lame-vbr:<0-9> or lame-cbr:<kbps>")


def _aac(kbps):
    if not os.access(AFCONVERT, os.X_OK):
        raise EncodeError("afconvert is missing (it comes with macOS)")
    return Encoder(f"aac{kbps}", AFCONVERT, ["-b", str(kbps * 1000)], kbps, ".m4a")


def _flame(binary, kbps):
    return Encoder(f"flame-cbr{kbps}", binary, ["--cbr", "-b", str(kbps)], kbps)


def _lame_vbr(binary, q):
    return Encoder(f"lame-v{q}", binary, ["-V", str(q)], VBR_KBPS[q])
