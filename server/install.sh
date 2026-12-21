#!/bin/zsh
# Installs MinAmp Server and Caddy as launchd agents that start at login.
# Safe to run again: it rebuilds what is missing and reloads both agents.
#   ./install.sh --with-flame   also builds the FLAME mp3 encoder (optional; see README: Encoding)
set -euo pipefail
SERVER_DIR="${0:A:h}"
CONF_DIR="$HOME/.config/minamp"
LOG_DIR="$HOME/Library/Logs/minamp"
AGENTS="$HOME/Library/LaunchAgents"
LABELS=(local.minamp.server local.minamp.caddy)

say() { print -- "==> $*"; }

# 1. Python environment
if [[ ! -x "$SERVER_DIR/.venv/bin/python" ]]; then
  say "Creating Python environment"
  python3 -m venv "$SERVER_DIR/.venv"
fi
"$SERVER_DIR/.venv/bin/pip" install -q -r "$SERVER_DIR/requirements.txt"

# Pinned versions of what this script downloads and builds. These are the ones tested here;
# raise them on purpose, not by accident.
XCADDY_VERSION=v0.4.7
CADDY_VERSION=v2.11.9
CADDY_CLOUDFLARE_VERSION=v0.2.4
FLAME_COMMIT=52c93171d231885837b2b93e355104547a317807

# 2. Caddy with the Cloudflare DNS module
if [[ ! -x "$SERVER_DIR/caddy/caddy" ]]; then
  command -v go >/dev/null || { print "Go is needed to build Caddy: brew install go"; exit 1; }
  say "Building Caddy with the Cloudflare DNS module"
  tmp=$(mktemp -d)
  GOBIN="$tmp" go install "github.com/caddyserver/xcaddy/cmd/xcaddy@$XCADDY_VERSION"
  "$tmp/xcaddy" build "$CADDY_VERSION" --with "github.com/caddy-dns/cloudflare@$CADDY_CLOUDFLARE_VERSION" \
    --output "$SERVER_DIR/caddy/caddy"
  rm -rf "$tmp"
fi

# 2b. FLAME on request. The default encoding (AAC) needs nothing installed.
if [[ ${1:-} == --with-flame && ! -x "$SERVER_DIR/tools/flame" ]]; then
  say "Building FLAME (github.com/marcoarment/flame)"
  tmp=$(mktemp -d)
  git clone -q https://github.com/marcoarment/flame.git "$tmp/flame"
  git -C "$tmp/flame" -c advice.detachedHead=false checkout -q "$FLAME_COMMIT"
  (cd "$tmp/flame/lame" && sh configure --disable-shared --enable-static >/dev/null && make -j"$(sysctl -n hw.ncpu)" >/dev/null)
  mkdir -p "$SERVER_DIR/tools"
  cp "$tmp/flame/lame/frontend/lame" "$SERVER_DIR/tools/flame"
  rm -rf "$tmp"
fi

# 3. Config and secrets (outside the repository)
mkdir -p "$LOG_DIR"
(umask 077; mkdir -p "$CONF_DIR")
chmod 700 "$CONF_DIR"
if [[ ! -f "$CONF_DIR/server.toml" ]]; then
  cp "$SERVER_DIR/server.example.toml" "$CONF_DIR/server.toml"
  say "Created $CONF_DIR/server.toml"
fi
if [[ ! -f "$CONF_DIR/secrets.env" ]]; then
  (umask 077
   sed "s/^MINAMP_TOKEN=.*/MINAMP_TOKEN=$(openssl rand -hex 32)/" "$SERVER_DIR/secrets.env.example" > "$CONF_DIR/secrets.env")
  chmod 600 "$CONF_DIR/secrets.env"
  say "Created $CONF_DIR/secrets.env with a new token. Set MINAMP_DOMAIN and CF_API_TOKEN in it, then run this again."
  exit 0
fi
chmod 600 "$CONF_DIR/secrets.env"
(
  CF_API_TOKEN=""
  MINAMP_DOMAIN=""
  while IFS= read -r line || [[ -n $line ]]; do
    line="${line%$'\r'}"
    trimmed="${line#"${line%%[![:space:]]*}"}"
    [[ -z "$trimmed" || "$trimmed" == \#* || "$trimmed" != *=* ]] && continue
    key="${trimmed%%=*}"
    val="${trimmed#*=}"
    key="${key%"${key##*[![:space:]]}"}"
    if [[ ${#val} -ge 2 && ( "$val" == \'*\' || "$val" == \"*\" ) ]]; then
      val="${val:1:-1}"
    fi
    case "$key" in
      CF_API_TOKEN|MINAMP_DOMAIN) typeset "$key=$val" ;;
    esac
  done < "$CONF_DIR/secrets.env"
  [[ -n "$CF_API_TOKEN" && -n "$MINAMP_DOMAIN" && "$MINAMP_DOMAIN" != music.example.com ]]
) || { print "Set MINAMP_DOMAIN and CF_API_TOKEN in $CONF_DIR/secrets.env first."; exit 1; }

# 4. Music folder
music_root=$("$SERVER_DIR/.venv/bin/python" -c 'import sys; sys.path.insert(0, sys.argv[1])
from minamp import config; print(config.load(require_token=False).music_root)' "$SERVER_DIR")
mkdir -p "$music_root"

# 5. launchd agents
mkdir -p "$AGENTS"
for label in $LABELS; do
  name=${label#local.minamp.}
  "$SERVER_DIR/.venv/bin/python" -c 'import plistlib, sys
src, dst, server_dir, log_dir = sys.argv[1:5]
with open(src, "rb") as f:
    data = plistlib.load(f)
def sub(v):
    if isinstance(v, str):
        return v.replace("__SERVER_DIR__", server_dir).replace("__LOG_DIR__", log_dir)
    if isinstance(v, list):
        return [sub(x) for x in v]
    if isinstance(v, dict):
        return {k: sub(val) for k, val in v.items()}
    return v
with open(dst, "wb") as f:
    plistlib.dump(sub(data), f)' \
    "$SERVER_DIR/launchd/$name.plist" "$AGENTS/$label.plist" "$SERVER_DIR" "$LOG_DIR"
  launchctl bootout "gui/$UID/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$UID" "$AGENTS/$label.plist"
  say "Started $label"
done
say "Done. Music folder: $music_root  Logs: $LOG_DIR"
