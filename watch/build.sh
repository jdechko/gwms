#!/bin/zsh
# Builds bin/MinAmp.prg for the Forerunner 965.
#
# Settings for a sideloaded app can't be edited in Garmin Connect, so the server URL and
# token are built in as the settings' defaults. They come from your secrets file and go
# only into gen/ and bin/, which git ignores.
set -euo pipefail
here="${0:A:h}"     # resolved before the cd, so a relative path works
cd "$here"
secrets="${MINAMP_SECRETS:-$HOME/.config/minamp/secrets.env}"
key="${MINAMP_DEVELOPER_KEY:-$HOME/.config/minamp/developer_key.der}"
device="${DEVICE:-fr965}"
sdk="${CIQ_SDK:-$(ls -d "$HOME/Library/Application Support/Garmin/ConnectIQ/Sdks/"connectiq-sdk-mac-* | sort | tail -1)}"

[[ -r $secrets ]] || { echo "missing $secrets (see server/secrets.env.example)" >&2; exit 1; }
[[ -r $key ]] || { echo "missing developer key $key (see watch/README.md)" >&2; exit 1; }
source "$here/../server/scripts/load-secrets.zsh"
load_secrets "$secrets" MINAMP_DOMAIN MINAMP_TOKEN MINAMP_WATCH_PLAYLISTS
: "${MINAMP_DOMAIN:?set MINAMP_DOMAIN in $secrets}" "${MINAMP_TOKEN:?set MINAMP_TOKEN in $secrets}"
playlists="${MINAMP_WATCH_PLAYLISTS:-}"

xml() { print -r -- "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
umask 077
mkdir -p gen bin
cat > gen/properties.xml <<XML
<properties>
    <property id="serverUrl" type="string">$(xml "https://$MINAMP_DOMAIN")</property>
    <property id="token" type="string">$(xml "$MINAMP_TOKEN")</property>
    <property id="playlists" type="string">$(xml "$playlists")</property>
</properties>
XML

"$sdk/bin/monkeyc" -d "$device" -f monkey.jungle -o bin/MinAmp.prg -y "$key" -w "$@"
