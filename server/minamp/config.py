"""Server configuration.

Secrets come only from the environment: MINAMP_TOKEN is the bearer token the
watch sends. Everything else (port, music folder, paths) comes from an optional
TOML file, which holds nothing secret.
"""
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("MINAMP_CONFIG", Path.home() / ".config" / "minamp" / "server.toml"))
TOKEN_ENV = "MINAMP_TOKEN"
WEB_PASSWORD_ENV = "MINAMP_WEB_PASSWORD"
MIN_WEB_PASSWORD_LENGTH = 8
MIN_TOKEN_LENGTH = 32


class ConfigError(Exception):
    pass


@dataclass
class Config:
    token: str
    web_password: str = ""      # from MINAMP_WEB_PASSWORD; empty turns the web page off
    music_root: Path = field(default_factory=lambda: Path.home() / "Music" / "MinAmp")
    port: int = 8765
    host: str = "127.0.0.1"
    cache_dir: Path = field(default_factory=lambda: Path.home() / "Library" / "Caches" / "minamp")
    log_dir: Path = field(default_factory=lambda: Path.home() / "Library" / "Logs" / "minamp")
    state_file: Path = field(
        default_factory=lambda: Path.home() / "Library" / "Application Support" / "minamp" / "watch-state.json")
    encode: str = "auto"        # see minamp/encode.py
    flame_path: str = ""
    lame_path: str = ""
    playlists: list | None = None   # folder names offered to the watch; None offers every folder
    secrets_path: Path | None = None    # secrets.env, set by the server so the web password can change


def _path(value) -> Path:
    return Path(os.path.expanduser(str(value)))


def load(path: Path = DEFAULT_PATH, env=None, require_token: bool = True) -> Config:
    """Reads the token from the environment and the rest from the TOML file, if present."""
    env = os.environ if env is None else env
    token = env.get(TOKEN_ENV, "")
    if require_token and len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError(f"Set {TOKEN_ENV} to a random string of at least {MIN_TOKEN_LENGTH} characters.")

    data = {}
    path = Path(path)
    if path.is_file():
        with path.open("rb") as f:
            data = tomllib.load(f)
        if "token" in data:
            raise ConfigError(f"Remove 'token' from {path}: the token belongs in {TOKEN_ENV}.")

    web_password = env.get(WEB_PASSWORD_ENV, "")
    if web_password and len(web_password) < MIN_WEB_PASSWORD_LENGTH:
        raise ConfigError(f"{WEB_PASSWORD_ENV} must be at least {MIN_WEB_PASSWORD_LENGTH} characters.")
    cfg = Config(token=token, web_password=web_password)
    if "music_root" in data:
        cfg.music_root = _path(data["music_root"])
    if "port" in data:
        cfg.port = int(data["port"])
    if "host" in data:
        cfg.host = str(data["host"])
    for key in ("cache_dir", "log_dir", "state_file"):
        if key in data:
            setattr(cfg, key, _path(data[key]))
    if "playlists" in data:
        names = data["playlists"]
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ConfigError(f"'playlists' in {path} must be a list of folder names.")
        cfg.playlists = names
    for key in ("encode", "flame_path", "lame_path"):
        if key in data:
            setattr(cfg, key, str(data[key]))
    return cfg
