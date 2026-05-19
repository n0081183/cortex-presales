#!/usr/bin/env bash
# Install launchd job for nightly sync. Optional.
set -euo pipefail
PLIST="${HOME}/Library/LaunchAgents/com.cortex-presales.sync.plist"
TEMPLATE="$(dirname "${BASH_SOURCE[0]}")/../launchd/cortex-sync.plist.example"
[ -f "$PLIST" ] && { echo "already installed: $PLIST"; exit 0; }
sed "s#__HOME__#${HOME}#g" "$TEMPLATE" > "$PLIST"
launchctl load "$PLIST"
echo "installed: $PLIST"
