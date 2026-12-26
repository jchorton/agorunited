#!/bin/sh
# Copy the private submission files to the private GitHub repository.
# Run by cron every six hours as the user agorunited-backup. See RUNBOOK.md.
#
# It leaves the time of this run in last-backup.txt and pushes even when nothing
# else changed. deploy/backup-check.yml, which runs on GitHub, sends the alarm
# when that time gets old, so a server that is switched off is noticed too.
set -eu

DATA=${AGORUNITED_DATA:-/var/lib/agorunited}
CLONE=${AGORUNITED_CLONE:-/var/lib/agorunited-backup/clone}
PUBLIC_URL=${AGORUNITED_PUBLIC_URL:-https://api.github.com/repos/jchorton/agorunited-submissions}

exec 9>"$CLONE/.git/agorunited-backup.lock"
flock -n 9 || { echo "another backup is still running"; exit 1; }

# These files hold email addresses. If a stranger can see the repository, stop.
if [ "$(curl -s -m 20 -o /dev/null -w '%{http_code}' "$PUBLIC_URL" || true)" = 200 ]; then
    echo "REFUSED: the backup repository is public. Make it private again."
    exit 1
fi

cd "$CLONE"
git reset -q --hard
git pull -q --rebase

# Plain files only: without -l, rsync skips links, so nothing outside these four
# folders can be drawn in. Items deleted here stay in the repository's history.
for folder in queue contacts held rejected; do
    rsync -rt --delete "$DATA/$folder/" "$folder/"
done
{ date +%s; date -u; } > last-backup.txt

git add -A
git -c user.name="AgorUnited backup" -c user.email="backup@agorunited.invalid" \
    commit -q --allow-empty -m "Backup $(date -u +%Y-%m-%dT%H:%MZ)"
git push -q
echo "backed up $(find queue -type f | wc -l) waiting submissions"
