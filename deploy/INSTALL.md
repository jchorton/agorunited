# Installing the site, the form and the backup

For a fresh Debian 12 or 13 server that has no other job. One script, `install.sh`, does the work. The
names it uses match the files in this folder.

Notes about a real server, such as its logins and address, do not belong in this public repository. Keep
them somewhere private.

You need:

- a fresh server, and an ordinary user on it who can use `sudo` and logs in with an SSH key
- a domain, and its `www` name, that already point at the server
- a private GitHub repository for the backups, called `YOU/PRIVATE-REPO` below

Installing never touches the domain's DNS or mail records.

## Install

As root, fetch the code:

    apt-get update && apt-get install -y sudo git &&
      git clone https://github.com/jchorton/agorunited /opt/agorunited

As the ordinary user:

    sudo bash /opt/agorunited/deploy/install.sh example.org YOU/PRIVATE-REPO

The script:

1. updates the system and installs nginx, gunicorn, Certbot and a firewall
2. makes the private folders and starts the form's service. It uses two users, so that a hole in the form
   does not give away the backup key.
3. builds the pages and puts them online
4. leaves only the login port, 80 and 443 open, and refuses password logins if the user running it has
   an SSH key. Root can still log in with a key.
5. gets an https certificate. Certbot asks you to accept its terms.
6. makes a key for the backup and waits while you add it to the private repository
7. checks everything and prints `ok` or `PROBLEM` for each part

If it stops, fix what it says and run it again. To repeat only the checks:

    sudo bash /opt/agorunited/deploy/install.sh check

The site tells browsers to use https only for one year (`Strict-Transport-Security`). If you are not sure
https will stay, remove that line from `nginx-site.conf` first.

## The alarm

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

## Afterwards

- **Is it backing up?** `sudo journalctl -t agorunited-backup`
- **Update the site or the form:**

      cd /opt/agorunited && sudo git pull && sudo python3 build.py &&
        sudo rsync -r --delete /opt/agorunited/site/ /var/www/agorunited/ &&
        sudo systemctl restart agorunited-intake

- **Update the web server's settings too,** if `deploy/nginx-site.conf` changed. Run the line above first:

      sudo cp /opt/agorunited/deploy/nginx-site.conf /etc/nginx/snippets/agorunited-site.conf &&
        sudo nginx -t && sudo systemctl reload nginx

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
