# Installing the site, the form and the backup

A general guide for a Debian 12 server, or anything newer that has nginx, systemd and Python 3.11. The
names below are examples that match the files in this folder. If you change a name, a path or a port,
change it in those files too.

Notes about a real server, such as its logins, its layout and what else runs on it, do not belong in this
public repository. Keep them somewhere private.

You need:

- a login that can use `sudo`
- a domain that already points at the server
- an nginx `server` block for that domain with a working HTTPS certificate, for example from Certbot
- a private GitHub repository for the backups, called `YOU/PRIVATE-REPO` below

Installing never requires a change to the domain's mail records. If something else already runs on the
server, take a backup and a snapshot first, and check that nothing below overwrites a file it uses.

## 1. Fetch

    sudo apt install nginx gunicorn git rsync curl
    sudo git clone https://github.com/jchorton/agorunited /opt/agorunited
    cd /opt/agorunited && python3 -m unittest discover tests

## 2. Private folders and the receiver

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
`sudo journalctl -u agorunited-intake`. If the port is taken, choose another and change it in
`agorunited-intake.service` and `nginx-site.conf`.

## 3. The backup key

The backup holds submissions and email addresses, so its repository must be private. This key opens that
repository and nothing else. Never use a personal access token here.

    cd /
    sudo -H -u agorunited-backup mkdir -m 700 /var/lib/agorunited-backup/.ssh
    sudo -H -u agorunited-backup ssh-keygen -t ed25519 -N '' -C agorunited-backup \
      -f /var/lib/agorunited-backup/.ssh/id_ed25519
    curl -s https://api.github.com/meta | python3 -c \
      'import json,sys; [print("github.com", k) for k in json.load(sys.stdin)["ssh_keys"]]' \
      | sudo -H -u agorunited-backup tee /var/lib/agorunited-backup/.ssh/known_hosts
    sudo cat /var/lib/agorunited-backup/.ssh/id_ed25519.pub

In the private repository on GitHub, open **Settings**, **Deploy keys**, **Add deploy key**. Paste the
line from the last command and tick **Allow write access**.

`deploy/backup.sh` refuses to run if strangers can see the repository. It checks the address in
`AGORUNITED_PUBLIC_URL`, so set that to yours, both here and as a line in the cron file:

    cd /
    sudo -H -u agorunited-backup git clone git@github.com:YOU/PRIVATE-REPO.git \
      /var/lib/agorunited-backup/clone
    sudo -H -u agorunited-backup env AGORUNITED_PUBLIC_URL=https://api.github.com/repos/YOU/PRIVATE-REPO \
      /opt/agorunited/deploy/backup.sh
    sudo cp /opt/agorunited/deploy/agorunited-backup.cron /etc/cron.d/agorunited-backup

It should say `backed up 0 waiting submissions`, and `last-backup.txt` should appear on GitHub.

## 4. The alarm

GitHub runs this one, not the server, because a server that is switched off cannot report itself. GitHub
only emails the account that added the file, so the check also sends a message to a mailbox you choose.

In the private repository on GitHub:

1. **Settings**, **Secrets and variables**, **Actions**, **New repository secret**. Add `SMTP_HOST`,
   `ALERTS_ADDRESS` and `ALERTS_PASSWORD`. Use a mailbox whose password opens nothing else, and never
   publish its address.
2. Add `deploy/backup-check.yml` as `.github/workflows/backup-check.yml`.
3. **Actions**, **Backup is recent**, **Run workflow**. With `0` it should fail and send a message. With
   `20` it should pass and send nothing.

If backups stop, the message arrives within about 24 hours of the last good one and repeats every 4 hours.

## 5. Put the site online

    cd /opt/agorunited && sudo python3 build.py
    sudo mkdir -p /var/www/agorunited
    sudo rsync -r --delete /opt/agorunited/site/ /var/www/agorunited/
    sudo cp /opt/agorunited/deploy/nginx-limits.conf /etc/nginx/conf.d/agorunited-submit-limits.conf
    sudo cp /opt/agorunited/deploy/nginx-site.conf /etc/nginx/snippets/agorunited-site.conf

Save a copy of the domain's nginx file outside `/etc/nginx`. Then, in its HTTPS `server` block, replace any
`root` and `location` lines with:

    include snippets/agorunited-site.conf;

Leave the certificate lines, and any `/.well-known/` location, alone. Then:

    sudo nginx -t && sudo systemctl reload nginx

Send a test submission of each kind through the site. Each should appear in `/var/lib/agorunited/queue`, and
an email address only in `/var/lib/agorunited/contacts`. Delete the test files afterwards. To undo, put the
saved nginx file back and reload.

The site sends `Strict-Transport-Security` for one year, so browsers will insist on https for that long. If
you are not sure https will stay, remove that line from `nginx-site.conf` first.

## Afterwards

- **Is it backing up?** `sudo journalctl -t agorunited-backup`
- **Update the site or the form:**

      cd /opt/agorunited && sudo git pull && sudo python3 build.py &&
        sudo rsync -r --delete /opt/agorunited/site/ /var/www/agorunited/ &&
        sudo systemctl restart agorunited-intake

- **Restore** from the server's copy of the private repository:

      for d in queue contacts held rejected; do
        sudo test -d /var/lib/agorunited-backup/clone/$d &&
          sudo rsync -rt /var/lib/agorunited-backup/clone/$d/ /var/lib/agorunited/$d/
      done
      sudo chown -R agorunited-intake:agorunited-intake /var/lib/agorunited

- **Turn the form off:** `sudo systemctl disable --now agorunited-intake`. The rest of the site stays up.
- **Limits** on submissions are at the top of `intake/receiver.py`.
- **The server sends no email.** The form only writes files.
- **When someone asks for their address to be removed,** find it with
  `sudo grep -ril ADDRESS /var/lib/agorunited` and delete that file from `contacts/`. The private
  repository's history still holds it until you remove it there too, for example with `git filter-repo`.
- **Change proposals** are not screened by the jobs in `docs/JOBS.md`. They stay in the queue marked
  `kind: proposal` until someone reads them.
