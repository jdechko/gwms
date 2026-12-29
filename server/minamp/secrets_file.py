"""Reads and changes the web password in secrets.env, leaving every other line as it is.

The format is the one scripts/load-secrets.zsh reads: the file is data, never shell code.
"""
import os
import re
import tempfile
from pathlib import Path

from .config import MIN_WEB_PASSWORD_LENGTH, WEB_PASSWORD_ENV

MAX_PASSWORD_LENGTH = 128
_LINE = re.compile(r"\s*(?:export\s+)?" + WEB_PASSWORD_ENV + r"\s*=(.*)")


def default_path() -> Path:
    return Path(os.environ.get("MINAMP_SECRETS") or Path.home() / ".config" / "minamp" / "secrets.env")


def read_password(path: Path) -> str:
    """The password as load-secrets.zsh would read it; empty if there is none."""
    found = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _LINE.fullmatch(line)
        if not m:
            continue
        val = m.group(1).lstrip()
        quoted = re.fullmatch(r"""(['"])((?:(?!\1).)*)\1(?:\s+#.*|\s*)""", val)
        if quoted:
            found = quoted.group(2)
        else:
            found = "" if val.startswith("#") else re.split(r"\s#", val)[0].rstrip()
    return found


def check_password(value: str):
    """Raises ValueError for a password that can't be used or stored."""
    if not MIN_WEB_PASSWORD_LENGTH <= len(value) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"Use {MIN_WEB_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters.")
    if "'" in value or not value.isprintable():
        raise ValueError("A password can't contain a single quote (') or line breaks.")


def write_password(path: Path, value: str):
    check_password(value)
    lines = path.read_text(encoding="utf-8").splitlines()
    new = f"{WEB_PASSWORD_ENV}='{value}'"
    at = [i for i, line in enumerate(lines) if _LINE.fullmatch(line)]
    if at:
        lines[at[0]] = new
        lines = [line for i, line in enumerate(lines) if i not in at[1:]]
    else:
        lines.append(new)
    real = path.resolve()                      # keep a symlinked secrets.env a symlink
    fd, tmp = tempfile.mkstemp(prefix=".secrets-", dir=real.parent)     # created mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, real)
    finally:
        Path(tmp).unlink(missing_ok=True)
