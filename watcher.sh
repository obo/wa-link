#!/bin/bash
# Cron watchdog: restart the bridge if it is not running (e.g. after a reboot).
# Does nothing while WhatsApp has logged us out (state/logged-out): that needs a manual re-pairing.
# crontab:  */10 * * * * /path/to/wa-link/watcher.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
pgrep -f "^$HERE/venv/bin/python $HERE/wa_link.py" >/dev/null && exit 0
[ -e "$HERE/state/logged-out" ] && exit 0
mkdir -p "$HERE/state"
echo "$(date '+%F %T') watcher: wa-link not running, restarting" >> "$HERE/state/watcher.log"
# use the personal variant with the Google Docs options when it exists (not versioned)
R="$HERE/restart.sh"; [ -x "$HERE/restart-with-personal-google-api.sh" ] && R="$HERE/restart-with-personal-google-api.sh"
exec setsid nohup "$R" >/dev/null 2>&1
