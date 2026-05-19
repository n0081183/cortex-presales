#!/usr/bin/env bash
set -euo pipefail
PLIST="${HOME}/Library/LaunchAgents/com.cortex-presales.sync.plist"
[ -f "$PLIST" ] || { echo "not installed"; exit 0; }
launchctl unload "$PLIST" || true
rm "$PLIST"
echo "uninstalled"
