# Putting the form and the backup on the server

Nothing here has been run on the real server. The program, the backup script and the nginx rules were
tested on another machine. Steps 1 to 6 change nothing a visitor can see. Step 7 replaces the live
site.

None of this touches DNS, the domain, name servers or mail.

You need: a root login on the server, about an hour, and the owner's GitHub account for steps 4 and 5.

## 1. Look first

For a fuller look that changes nothing, do [SURVEY.md](SURVEY.md) before this step.

    cat /etc/debian_version && free -m && df -h /
    ls /etc/nginx/sites-enabled/ && nginx -T | grep -n -E 'server_name|root|include|location'
    ss -ltnp

Note which file holds the `server` block for agorunited.org. If port 8011 is taken, choose another and
change it in both `agorunited-intake.service` and `nginx-site.conf`. Take a DigitalOcean snapshot.

## 2. Install and fetch

    apt install gunicorn git rsync curl
    git clone https://github.com/jchorton/agorunited /opt/agorunited
    cd /opt/agorunited && python3 -m unittest discover tests

## 3. Private folders and the receiver

Two users, so that a hole in the form does not give away the backup key.

    adduser --system --group --no-create-home agorunited-intake
    adduser --system --group --home /var/lib/agorunited-backup agorunited-backup
    adduser agorunited-backup agorunited-intake
    chmod 700 /var/lib/agorunited-backup
    install -d -o agorunited-intake -g agorunited-intake -m 2750 /var/lib/agorunited
    for d in queue contacts held rejected; do
      install -d -o agorunited-intake -g agorunited-intake -m 2750 /var/lib/agorunited/$d
    done
    cp deploy/agorunited-intake.service /etc/systemd/system/
    systemctl daemon-reload && systemctl enable --now agorunited-intake
    curl -i http://127.0.0.1:8011/submit

The last command should answer `405`. If the service does not start, read
`journalctl -u agorunited-intake`.

## 4. The backup key

This key opens one repository and nothing else. Never use a personal access token here.

    B="runuser -u agorunited-backup --"
    cd /var/lib/agorunited-backup && $B mkdir -m 700 .ssh
    $B ssh-keygen -t ed25519 -N '' -C agorunited-backup -f /var/lib/agorunited-backup/.ssh/id_ed25519
    curl -s https://api.github.com/meta | python3 -c \
      'import json,sys; [print("github.com", k) for k in json.load(sys.stdin)["ssh_keys"]]' \
      | $B tee .ssh/known_hosts
    cat .ssh/id_ed25519.pub

In GitHub, open `agorunited-submissions`, then **Settings**, **Deploy keys**, **Add deploy key**. Paste
the line from the last command and tick **Allow write access**. Check that the repository still says
**Private**. Then:

    $B git clone git@github.com:jchorton/agorunited-submissions.git clone
    $B /opt/agorunited/deploy/backup.sh
    cp /opt/agorunited/deploy/agorunited-backup.cron /etc/cron.d/agorunited-backup

It should say `backed up 0 waiting submissions`, and `last-backup.txt` should appear on GitHub.

## 5. The alarm

GitHub runs this one, not the server, because a server that is switched off cannot report itself. GitHub
can only send its own failure email to the account that added the file, so the check also logs in to the
alerts mailbox and leaves a message there.

The **owner** does this, signed in to GitHub, in `agorunited-submissions`:

1. **Settings**, **Secrets and variables**, **Actions**, **New repository secret**. Add three:
   - `SMTP_HOST`: the server name in MXroute's "Important Account Information" email, ending in
     `.mxrouting.net`
   - `ALERTS_ADDRESS`: the alerts mailbox, as a full address
   - `ALERTS_PASSWORD`: that mailbox's password. Use one that opens nothing else.
2. **Add file**, **Create new file**, name it `.github/workflows/backup-check.yml`, and paste in
   `deploy/backup-check.yml`.
3. **Actions**, **Backup is recent**, **Run workflow**, enter `0` and run it. It should fail, and a
   message should reach the alerts mailbox. GitHub's own email should reach the address on the GitHub
   account; if not, turn on email for Actions at <https://github.com/settings/notifications>.
4. Run it again with `20`. It should pass and send nothing.

If backups stop, the message arrives within about 24 hours of the last good one and repeats every 4 hours
until it is fixed.

The alerts address appears nowhere in this public repository, so that anything arriving there is real.
Keep it that way.

## 6. Prepare the switch

    cd /opt/agorunited && git pull && python3 build.py
    mkdir -p /var/www/agorunited && rsync -r --delete site/ /var/www/agorunited/
    cp deploy/nginx-limits.conf /etc/nginx/conf.d/agorunited-limits.conf
    cp deploy/nginx-site.conf /etc/nginx/snippets/agorunited-site.conf

## 7. Switch the live site

**Only with the owner's yes, given for this step.**

Copy the site's nginx file to root's home folder, outside `/etc/nginx`. In the original, find the
`server` block for port 443 and replace its `root` and `location` lines with
`include snippets/agorunited-site.conf;`. Leave every line marked "managed by Certbot", and any
`/.well-known/` location, alone. Then:

    nginx -t && systemctl reload nginx
    certbot renew --dry-run

Send one test submission of each of the three kinds through the site, one of them with an email address. Check that:

- each appears in `/var/lib/agorunited/queue`
- the address is only in `/var/lib/agorunited/contacts`
- all of them reach the private repository after `runuser -u agorunited-backup -- /opt/agorunited/deploy/backup.sh`

Then delete the test files.

**To undo:** put the saved nginx file back and run `nginx -t && systemctl reload nginx`. The old site
returns at once, so leave its service and database running until the new site has settled.

## Afterwards

- **Is it backing up?** `journalctl -t agorunited-backup`
- **Update the site or the form:** `cd /opt/agorunited && git pull && python3 build.py && rsync -r --delete site/ /var/www/agorunited/ && systemctl restart agorunited-intake`
- **Restore:** clone the private repository, copy its four folders into `/var/lib/agorunited`, then
  `chown -R agorunited-intake:agorunited-intake /var/lib/agorunited`.
- **Turn the form off:** `systemctl disable --now agorunited-intake`. The rest of the site stays up.
- **Limits** are at the top of `intake/receiver.py`: 10 submissions an hour and 30 a day from one
  network, 300 a day in all, 2,000 waiting, 256 KB each.

## Email

Every mailbox holds 50 MB and sends at most 50 messages a day.

- **The server sends no email.** The form only writes files, so a flood of submissions cannot use up a
  mailbox. DigitalOcean blocks outgoing ports 25, 465 and 587. If the server ever does need to send,
  MXroute also accepts mail on port 2525, which is not on that list.
- **The alarm** sends one message per failed check, six a day at most, and never retries.
- **Telling contributors that a problem closed** is not built, because nothing can close yet. It should
  send from the noreply mailbox, one message per person per closed problem, by hand rather than on a
  timer. It must record who has been told before it can run twice, and stop at 40 messages a day.

**When someone asks for their address to be removed:** find it with
`grep -ril ADDRESS /var/lib/agorunited` and delete that file from `contacts/`. The next backup removes it
from the current copy but not from the private repository's history. To clear that too, run
`git filter-repo --invert-paths --path contacts/SUB-....txt` on a fresh clone, force-push it, and replace
the server's copy in `/var/lib/agorunited-backup/clone` with a new clone.

## Known gaps

- The screening job in `docs/JOBS.md` takes approaches and problems. It skips change proposals, which
  stay in the queue marked `kind: proposal` until someone reads them there.
- Someone who took over the whole server could overwrite the backup, because the key can write.
  DigitalOcean's own backups are the second copy.
- They could also use that key to change the alarm and read the alerts mailbox's password. That is why
  that password must open nothing else.
