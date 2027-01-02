#!/bin/bash
# Set up the daily run on this Mac. Safe to run again, e.g. after pyproject.toml changes.
#   scripts/install_mac.sh              install or update
#   scripts/install_mac.sh --uninstall  stop the daily run (keeps the files)
set -euo pipefail

LABEL="com.internalert.daily"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/internalert.log"
# A separate copy of the repo, always on main. The daily run then never sees half-finished edits
# or a practice branch in the folder you work in.
APP="$HOME/Library/Application Support/internalert"
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
if [ "${1:-}" = "--uninstall" ]; then
  rm -f "$PLIST"
  echo "Daily run stopped."
  exit 0
fi

if [ -d "$APP/.git" ]; then
  git -C "$APP" pull -q --rebase
else
  git clone -q --branch main "$(git -C "$PROJECT" remote get-url origin)" "$APP"
fi

PYTHON="$(command -v python3.12 || echo "$PROJECT/.venv/bin/python")"
[ -x "$APP/.venv/bin/python" ] || "$PYTHON" -m venv "$APP/.venv"
"$APP/.venv/bin/python" -m pip install -q -e "$APP"

# Both copies share one .env, kept in the project folder and readable only by you.
[ -f "$PROJECT/.env" ] || cp "$PROJECT/.env.example" "$PROJECT/.env"
chmod 600 "$PROJECT/.env"
ln -sf "$PROJECT/.env" "$APP/.env"

# Start at login, then hourly from 9 AM to 9 PM. The hourly starts are retries: once a run has
# succeeded, the rest of that day's do nothing. A start missed while asleep happens on waking.
HOURS=""
for hour in $(seq 9 21); do
  HOURS="$HOURS<dict><key>Hour</key><integer>$hour</integer><key>Minute</key><integer>0</integer></dict>"
done
mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
cat > "$PLIST" <<PLIST_END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$APP/scripts/run_daily.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>StartCalendarInterval</key><array>$HOURS</array>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PLIST_END
plutil -lint -s "$PLIST"
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed. Runs at login and from 9 AM. Log: $LOG"
