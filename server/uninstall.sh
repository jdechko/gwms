#!/bin/zsh
# Stops and removes the MinAmp Server launchd agents. Keeps your music, config, secrets,
# logs and certificates; the last lines say how to remove those too.
set -uo pipefail
for label in local.minamp.server local.minamp.caddy; do
  launchctl bootout "gui/$UID/$label" 2>/dev/null && print "Stopped $label"
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
done
print "Agents removed. To remove everything else as well:"
print "  rm -rf ~/.config/minamp ~/Library/Logs/minamp ~/Library/Caches/minamp \"$HOME/Library/Application Support/minamp\""
print "Certificates are in ~/Library/Application Support/Caddy (shared with any other Caddy setup)."
