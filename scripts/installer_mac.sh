#!/bin/bash
# Installe le bot sur le Mac : environnement Python + lancement automatique chaque minute (launchd).
# Usage : ./scripts/installer_mac.sh        (relancer sans risque)
#         BOT_DONNEES=~/mes-donnees ./scripts/installer_mac.sh  (données dans un autre dossier)
#         ./scripts/installer_mac.sh --stop (arrêter le bot)
set -euo pipefail

DOSSIER="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.botfinance.tick"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [[ "${1:-}" == "--stop" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Bot arrêté."
  exit 0
fi

cd "$DOSSIER"
python3 -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt
mkdir -p logs "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DOSSIER/.venv/bin/python</string>
    <string>$DOSSIER/bot.py</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <!-- launchd a un PATH minimal : il faut ~/.local/bin pour claude (réveil sur alerte) -->
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin</string>
    <key>GIT_TERMINAL_PROMPT</key><string>0</string>
    <key>BOT_DONNEES</key><string>${BOT_DONNEES:-$DOSSIER}</string>
  </dict>
  <key>WorkingDirectory</key><string>$DOSSIER</string>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <!-- laisser vivre le réveil d'agent lancé en arrière-plan après la fin du passage -->
  <key>AbandonProcessGroup</key><true/>
  <key>StandardOutPath</key><string>$DOSSIER/logs/bot.log</string>
  <key>StandardErrorPath</key><string>$DOSSIER/logs/erreurs.log</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Bot installé : il tourne chaque minute. Journal : $DOSSIER/logs/bot.log"
