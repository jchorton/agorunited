# Putting the form and the backup on the server

Apart from the database copy in step 1, nothing here has been run on the real server. The program, the backup script and the nginx rules were
tested on another machine. The steps were corrected after a read-only survey of the server on
2026-12-27. Steps 1 to 6 change nothing a visitor can see, apart from the minute or two of the reboot
in step 1. Step 7 replaces the live site.

None of this touches DNS, the domain, name servers or mail. The domain is registered at
Namecheap, but its name servers there are set to DigitalOcean's, so the live DNS records, mail included,
are the ones on DigitalOcean's **Networking** page. **Never delete the domain there.** Nothing in this
runbook could break email, but that would, and so would closing the DigitalOcean account, changing the
name servers at Namecheap or letting the domain expire. Deleting the droplet does not.

You need: the usual login on the server, about an hour, and the owner's GitHub account for steps 4 and 5.
Log in as yourself (`jchorton`), not as root, which cannot log in directly. Each command says `sudo` where it
needs it, so copy them as they are. Every block works from any folder and after a new login. Where a command
has no `sudo`, do not add it.

**Do not use git in the old site's folder.** See step 1.

## 1. Make it safe to undo

For a fuller look that changes nothing, do [SURVEY.md](SURVEY.md) before this step.

**Save the database.** Undoing the switch needs the old database, and the server had no recent copy.

    sudo sh -c 'umask 077; cd / && runuser -u postgres -- pg_dumpall > /root/old-site-database.sql'
    sudo ls -l /root/old-site-database.sql && sudo tail -5 /root/old-site-database.sql

It must not be empty, and must say `PostgreSQL database cluster dump complete` at the end. It holds personal
data and passwords, so leave it in root's folder and never put it in a repository.

**Take a snapshot.** In DigitalOcean, open the droplet, then **Backups & Snapshots**, **Snapshots**, and
take one. Wait until it is listed. Do not go on without both copies.

**Retire the old update script.** `apply-security-updates.sh`, in the folder above the old site's code,
puts the old nginx files back and reboots the server. It did its job in November. First check that
nothing runs it by itself, then rename it:

    sudo grep -rs apply-security-updates /etc/cron* /etc/systemd/system /var/spool/cron
    cd /home/jchorton/agor-django
    sudo mv apply-security-updates.sh apply-security-updates.sh.retired
    sudo chmod a-x apply-security-updates.sh.retired

The `grep` should print nothing. If it prints a line, stop and find out what that is.

**Disconnect the old folder from GitHub.** Its address there now leads to this public repository, because
the old repository was renamed and this one took its name. A push from there could publish the old
site's history.

    git -C /home/jchorton/agor-django/agorunited remote remove origin
    git -C /home/jchorton/agor-django/agorunited remote -v

No `sudo` here, because the folder is yours. The second command should print nothing.

**Reboot, on an earlier day than the switch.** One has been waiting since 18 December. Done separately,
any fault has one obvious cause.

    sudo reboot

A few minutes later, check that the old site and its `/about/` page still open.

**Look around.**

    cat /etc/debian_version && free -m && df -h /
    ls /etc/nginx/sites-enabled/ && sudo nginx -T 2>/dev/null | grep -n -E 'server_name|root|include|location'
    sudo ss -ltnp

The live site's file is `/etc/nginx/sites-available/agorunited2`, linked from `sites-enabled`. If port 8011 is taken, choose another and
change it in both `agorunited-intake.service` and `nginx-site.conf`.

## 2. Install and fetch

    sudo apt install gunicorn git rsync curl
    sudo git clone https://github.com/jchorton/agorunited /opt/agorunited
    cd /opt/agorunited && python3 -m unittest discover tests

## 3. Private folders and the receiver

Two users, so that a hole in the form does not give away the backup key.

    sudo adduser --system --group --no-create-home agorunited-intake
    sudo adduser --system --group --home /var/lib/agorunited-backup agorunited-backup
    sudo adduser agorunited-backup agorunited-intake
    sudo chmod 700 /var/lib/agorunited-backup
    sudo install -d -o agorunited-intake -g agorunited-intake -m 2750 /var/lib/agorunited
    for d in queue contacts held rejected; do
      sudo install -d -o agorunited-intake -g agorunited-intake -m 2750 /var/lib/agorunited/$d
    done
    sudo cp /opt/agorunited/deploy/agorunited-intake.service /etc/systemd/system/
    sudo systemctl daemon-reload && sudo systemctl enable --now agorunited-intake
    curl -i http://127.0.0.1:8011/submit

The last command should answer `405`. If the service does not start, read
`sudo journalctl -u agorunited-intake`.

## 4. The backup key

This key opens one repository and nothing else. Never use a personal access token here.

    cd /
    sudo -H -u agorunited-backup mkdir -m 700 /var/lib/agorunited-backup/.ssh
    sudo -H -u agorunited-backup ssh-keygen -t ed25519 -N '' -C agorunited-backup \
      -f /var/lib/agorunited-backup/.ssh/id_ed25519
    curl -s https://api.github.com/meta | python3 -c \
      'import json,sys; [print("github.com", k) for k in json.load(sys.stdin)["ssh_keys"]]' \
      | sudo -H -u agorunited-backup tee /var/lib/agorunited-backup/.ssh/known_hosts
    sudo cat /var/lib/agorunited-backup/.ssh/id_ed25519.pub

The `tee` command should print a few lines starting with `github.com`. The files must belong to
`agorunited-backup`, which is why these run as that user and not as root.

In GitHub, open `agorunited-submissions`, then **Settings**, **Deploy keys**, **Add deploy key**. Paste
the line from the last command and tick **Allow write access**. Check that the repository still says
**Private**. Then:

    cd /
    sudo -H -u agorunited-backup git clone git@github.com:jchorton/agorunited-submissions.git \
      /var/lib/agorunited-backup/clone
    sudo -H -u agorunited-backup /opt/agorunited/deploy/backup.sh
    sudo cp /opt/agorunited/deploy/agorunited-backup.cron /etc/cron.d/agorunited-backup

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

    cd /opt/agorunited && sudo git pull && sudo python3 build.py
    sudo mkdir -p /var/www/agorunited
    sudo rsync -r --delete /opt/agorunited/site/ /var/www/agorunited/
    sudo cp /opt/agorunited/deploy/nginx-limits.conf /etc/nginx/conf.d/agorunited-submit-limits.conf
    sudo cp /opt/agorunited/deploy/nginx-site.conf /etc/nginx/snippets/agorunited-site.conf
    sudo nginx -t

Note the name `agorunited-submit-limits.conf`. **Leave the existing `agorunited-limits.conf` alone.** The
old site cannot run without it, so overwriting it would take the site down at the next restart and would
stop the undo from working. If `nginx -t` reports an error, delete the two files just copied and stop:

    sudo rm /etc/nginx/conf.d/agorunited-submit-limits.conf /etc/nginx/snippets/agorunited-site.conf

## 7. Switch the live site

**Only with the owner's yes, given for this step.**

Check that the database copy and the snapshot from step 1 exist. Then save the site's nginx file outside
`/etc/nginx` and open the original:

    sudo ls -l /root/old-site-database.sql
    sudo cp /etc/nginx/sites-available/agorunited2 /root/agorunited2.before-switch
    sudo nano /etc/nginx/sites-available/agorunited2

In the first `server` block, delete all five `location` sections and put the `include` line in their
place. Change nothing else. The first block should then read:

    server {
        server_name agorunited.org www.agorunited.org ;

        include snippets/agorunited-site.conf;

        listen 443 ssl; # managed by Certbot
        ... the other Certbot lines, as they were
    }

Leave the second `server` block, for port 80, alone. It sends visitors from http to https. Then:

    sudo nginx -t && sudo systemctl reload nginx
    sudo certbot renew --dry-run

If `nginx -t` reports an error, nothing has changed for visitors yet. Put the saved file back.

Check the pages and the https-only header:

    for p in / /about.html; do
      curl -sS -o /dev/null -w "$p %{http_code}\n" https://agorunited.org$p
    done
    curl -sSI https://agorunited.org/ | grep -i strict-transport

Expect `200` twice, then the header.

Send one test submission of each of the three kinds through the site, one of them with an email address. Check that:

- each appears in the queue: `sudo ls -l /var/lib/agorunited/queue`
- the address is only in `contacts`, with the address you used in place of ADDRESS:
  `sudo grep -rl ADDRESS /var/lib/agorunited`
- all of them reach the private repository after this:

      cd / && sudo -H -u agorunited-backup /opt/agorunited/deploy/backup.sh

Then delete the test files by name, using the names the first two checks showed. A `*` will not work,
because your login cannot look inside these folders:

    sudo rm /var/lib/agorunited/queue/NAME
    sudo rm /var/lib/agorunited/contacts/NAME

**To undo:**

    sudo cp /root/agorunited2.before-switch /etc/nginx/sites-available/agorunited2
    sudo nginx -t && sudo systemctl reload nginx

The old site returns at once. That works only while these are untouched, so leave them until the new site
has settled: the old `agorunited-limits.conf`, `gunicorn.socket`, `gunicorn.service`, PostgreSQL, the old
site's folder, and the `user` line in `/etc/nginx/nginx.conf`.

## Decisions recorded here

- **https only (HSTS): kept.** The old site sent `Strict-Transport-Security` for one year, and the new one
  sends the same. Browsers that saw it insist on https for up to a year whatever we do, so dropping it
  gains nothing. It means https must keep working, and Certbot renews the certificate by itself.
- **Old links: dropped.** `/about/`, `/assist/` and the old site's other addresses answer 404. The owner does
  not want them kept.

## Afterwards

- **Is it backing up?** `sudo journalctl -t agorunited-backup`
- **Update the site or the form:**

      cd /opt/agorunited && sudo git pull && sudo python3 build.py &&
        sudo rsync -r --delete /opt/agorunited/site/ /var/www/agorunited/ &&
        sudo systemctl restart agorunited-intake

- **Restore** from the server's copy of the private repository. If that copy is gone, clone it again as in
  step 4 first. A folder that was empty is not in the copy, so it is skipped.

      for d in queue contacts held rejected; do
        sudo test -d /var/lib/agorunited-backup/clone/$d &&
          sudo rsync -rt /var/lib/agorunited-backup/clone/$d/ /var/lib/agorunited/$d/
      done
      sudo chown -R agorunited-intake:agorunited-intake /var/lib/agorunited

- **Turn the form off:** `sudo systemctl disable --now agorunited-intake`. The rest of the site stays up.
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
`sudo grep -ril ADDRESS /var/lib/agorunited` and delete that file from `contacts/` with `sudo rm`. The next backup removes it
from the current copy but not from the private repository's history. To clear that too, run
`git filter-repo --invert-paths --path contacts/SUB-....txt` on a fresh clone on your own computer, force-push it, and replace
the server's copy in `/var/lib/agorunited-backup/clone` with a new clone.

## Known gaps

- The screening job in `docs/JOBS.md` takes approaches and problems. It skips change proposals, which
  stay in the queue marked `kind: proposal` until someone reads them there.
- Someone who took over the whole server could overwrite the backup, because the key can write.
  DigitalOcean's own backups are the second copy.
- They could also use that key to change the alarm and read the alerts mailbox's password. That is why
  that password must open nothing else.
