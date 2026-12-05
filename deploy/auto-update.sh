#!/usr/bin/env bash
# AH Ledger auto-update. Cron runs this every 5 minutes on the home server.
# If GitHub has new code: rebuild, check health, and tell the owner via ntfy.
# If the new version doesn't come up healthy: roll back to the previous version.
# .env and data/ are not in git, so updates never touch settings or the database.
set -uo pipefail

# Everything is inside main(), so bash reads the whole script before running it.
# (The update replaces this file while it runs.)
main() {
    cd "$(dirname "$0")/.."
    BRANCH=main

    exec 9>/tmp/ah-ledger-update.lock
    flock -n 9 || exit 0                       # an update is already running

    git fetch --quiet origin "$BRANCH" || { echo "$(date -Is) fetch failed"; exit 1; }
    OLD=$(git rev-parse -q --verify HEAD || true)   # empty on the very first update
    NEW=$(git rev-parse "origin/$BRANCH")
    [ "$OLD" = "$NEW" ] && exit 0
    [ "$NEW" = "$(cat deploy/failed-commit 2>/dev/null)" ] && exit 0   # already failed once; wait for a newer push

    notify() {   # $1 message, $2 ntfy tag
        local url
        url=$(grep -E '^NTFY_URL=' .env 2>/dev/null | cut -d= -f2-)
        [ -n "$url" ] && curl -s -m 10 -H "Title: AH Ledger server" -H "Tags: $2" -d "$1" "$url" >/dev/null
        return 0
    }

    stamp() {    # lets /api/health say which version is running
        git log -1 --format='%h %cs %s' > server/app/version.txt
    }

    healthy() {
        for _ in $(seq 1 "${AHL_HEALTH_TRIES:-30}"); do
            curl -sf -m 3 http://localhost:8077/api/health | grep -q '"ah-ledger"' && return 0
            sleep 2
        done
        return 1
    }

    echo "$(date -Is) updating ${OLD:0:7} -> ${NEW:0:7}"
    git reset --hard --quiet "$NEW"
    stamp
    if docker compose up -d --build && healthy; then
        echo "$(date -Is) ok: $(git log -1 --format='%h %s')"
        notify "Updated: $(git log -1 --format='%s')" "white_check_mark"
    else
        echo "$NEW" > deploy/failed-commit
        if [ -n "$OLD" ]; then
            echo "$(date -Is) new version failed, rolling back to ${OLD:0:7}"
            git reset --hard --quiet "$OLD"
            stamp
            docker compose up -d --build
            notify "Update ${NEW:0:7} failed and was rolled back. Log: $PWD/deploy/update.log" "warning"
        else
            echo "$(date -Is) new version failed and there is no older version to go back to"
            notify "Update ${NEW:0:7} failed. Log: $PWD/deploy/update.log" "warning"
        fi
    fi
}
main "$@"
exit
