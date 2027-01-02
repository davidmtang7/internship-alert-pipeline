#!/bin/bash
# One daily run on this Mac: get the latest code, run, then save state/seen.db to GitHub.
# launchd starts it (see install_mac.sh). Arguments go to `internalert run`, for example:
#   run_daily.sh --max-calls 300
# With no arguments it does nothing if today's run already succeeded.
set -euo pipefail

# launchd starts with a bare PATH; Homebrew is where gh (used for the git login) lives.
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."

# Only one run at a time: two would email the same listings twice.
if [ -z "${INTERNALERT_LOCKED:-}" ]; then
  export INTERNALERT_LOCKED=1
  exec /usr/bin/lockf -t 0 .git/internalert.lock "$PWD/scripts/run_daily.sh" "$@"
fi

save_state() {
  git add state/seen.db
  git diff --cached --quiet || git -c user.name="internalert" -c user.email="internalert@localhost" \
    commit -qm "Update listing state"
  git push -q
}

echo "--- $(date '+%Y-%m-%d %H:%M:%S') start"

# Right after login or waking up, Wi-Fi can take a moment. Give up after five minutes; launchd
# tries again on the next hour.
for attempt in $(seq 1 30); do
  curl -sf -o /dev/null --max-time 10 https://github.com && break
  [ "$attempt" -eq 30 ] && { echo "No network; giving up for now"; exit 1; }
  sleep 10
done

# Save anything an interrupted run left behind before pulling, or the pull would refuse.
save_state || true
git -c user.name="internalert" -c user.email="internalert@localhost" pull -q --rebase

[ "$#" -eq 0 ] && set -- --once-per-day
# caffeinate keeps the Mac from idling to sleep halfway through.
status=0
caffeinate -i .venv/bin/python -W ignore -m internalert run "$@" || status=$?
# Saved even after a failure: scores already paid for and emails already sent must be remembered.
save_state
exit "$status"
