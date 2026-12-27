#!/bin/bash
# Install the site, the form and the backup on a fresh Debian 12 or 13 server.
#
#   sudo bash /opt/agorunited/deploy/install.sh DOMAIN OWNER/PRIVATE-REPO
#   sudo bash /opt/agorunited/deploy/install.sh check
#
# It asks two things: the certificate's terms of service, and a key to paste into
# GitHub. If it stops, fix what it says and run it again: finished work is kept.
# See INSTALL.md.
set -euo pipefail

APP=/opt/agorunited
DATA=/var/lib/agorunited
BACKUP=/var/lib/agorunited-backup
WEB=/var/www/agorunited
SITE=/etc/nginx/sites-available/agorunited
SETTINGS=/etc/agorunited-install.conf
LOG=/var/log/agorunited-install.log

say()  { printf '\n== %s\n' "$*"; }
stop() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }
as_backup() { (cd / && sudo -H -u agorunited-backup env GIT_SSH_COMMAND='ssh -o BatchMode=yes' "$@"); }

packages() {
    say "1 of 8: system packages (a few minutes)"
    export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
    local apt=(apt-get -q -y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confold)
    echo "Details go to $LOG."
    { "${apt[@]}" update && "${apt[@]}" upgrade &&
        "${apt[@]}" install nginx gunicorn git rsync curl certbot python3-certbot-nginx cron ufw \
            unattended-upgrades openssh-client; } > "$LOG" 2>&1 < /dev/null ||
        { tail -n 20 "$LOG"; stop "the packages did not install. The lines above say why."; }
    printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' \
        > /etc/apt/apt.conf.d/20auto-upgrades
}

receiver() {
    say "2 of 8: private folders and the form's service"
    # Two users, so that a hole in the form does not give away the backup key.
    id agorunited-intake >/dev/null 2>&1 ||
        adduser --quiet --system --group --no-create-home agorunited-intake
    id agorunited-backup >/dev/null 2>&1 ||
        adduser --quiet --system --group --home "$BACKUP" agorunited-backup
    usermod -aG agorunited-intake agorunited-backup
    chmod 700 "$BACKUP"
    install -d -o agorunited-intake -g agorunited-intake -m 2750 "$DATA"
    for d in queue contacts held rejected; do
        install -d -o agorunited-intake -g agorunited-intake -m 2750 "$DATA/$d"
    done
    cp "$APP/deploy/agorunited-intake.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --quiet agorunited-intake
    systemctl restart agorunited-intake
}

pages() {
    say "3 of 8: the pages"
    (cd "$APP" && python3 build.py)
    install -d -m 755 "$WEB"
    rsync -r --delete "$APP/site/" "$WEB/"
}

web() {
    say "4 of 8: the web server"
    cp "$APP/deploy/nginx-limits.conf" /etc/nginx/conf.d/agorunited-submit-limits.conf
    cp "$APP/deploy/nginx-site.conf" /etc/nginx/snippets/agorunited-site.conf
    # Certbot edits this file later, so it is written only once.
    if ! grep -qs 'managed by Certbot' "$SITE"; then
        cat > "$SITE" <<EOF
server {
    listen 80;
    server_name $DOMAIN www.$DOMAIN;
    include snippets/agorunited-site.conf;
}
EOF
    fi
    ln -sf "$SITE" /etc/nginx/sites-enabled/agorunited
    rm -f /etc/nginx/sites-enabled/default
    nginx -t || stop "nginx refused its settings. The lines above say why."
    systemctl enable --quiet --now nginx
    systemctl reload nginx
}

guard() {
    say "5 of 8: firewall and login"
    local port ports
    mkdir -p /run/sshd      # sshd will not report its settings without this folder
    ports=$(sshd -T | awk '$1 == "port" {print $2}')
    # Without the login port the firewall would lock everyone out.
    [ -n "$ports" ] || stop "could not find out which port is used to log in."
    for port in $ports 80 443; do
        ufw allow "$port/tcp" >/dev/null
    done
    ufw --force enable
    # Close password logins, but only once an ordinary user has a key. Root can still
    # log in with a key, as a way back in if the ordinary account breaks.
    local home=""
    [ "${SUDO_USER:-root}" = root ] || home=$(getent passwd "$SUDO_USER" | cut -d: -f6)
    if [ -n "$home" ] && [ -s "$home/.ssh/authorized_keys" ]; then
        printf 'PermitRootLogin prohibit-password\nPasswordAuthentication no\n' > /etc/ssh/sshd_config.d/01-agorunited.conf
        sshd -t || { rm /etc/ssh/sshd_config.d/01-agorunited.conf; stop "sshd refused its settings."; }
        systemctl try-reload-or-restart ssh
        echo "From now on logging in needs an SSH key. Passwords are refused."
    else
        echo "Password logins were left as they are: no ordinary user with an SSH key ran this."
    fi
}

certificate() {
    say "6 of 8: the https certificate"
    local names=(-d "$DOMAIN")
    getent ahostsv4 "$DOMAIN" >/dev/null || stop "$DOMAIN does not lead to any address yet."
    getent ahostsv4 "www.$DOMAIN" >/dev/null && names+=(-d "www.$DOMAIN")
    # Certbot asks you to accept its terms. That answer is yours, so it is not filled in here.
    certbot --nginx "${names[@]}" --redirect --keep-until-expiring --register-unsafely-without-email ||
        stop "no certificate. The lines above say why. Fix that and run this again."
}

backup() {
    say "7 of 8: the backup"
    local remote="git@github.com:$PRIVATE.git" key="$BACKUP/.ssh/id_ed25519"
    as_backup mkdir -p -m 700 "$BACKUP/.ssh"
    [ -f "$key" ] || as_backup ssh-keygen -q -t ed25519 -N '' -C agorunited-backup -f "$key"
    curl -fsS https://api.github.com/meta |
        python3 -c 'import json,sys; [print("github.com", k) for k in json.load(sys.stdin)["ssh_keys"]]' |
        as_backup tee "$BACKUP/.ssh/known_hosts" >/dev/null
    if ! writable; then
        cat <<EOF

The server needs permission to save backups. In a browser, open:

    https://github.com/$PRIVATE/settings/keys/new

Title: server backup. Key: the whole line below. Tick "Allow write access", then "Add key".

$(cat "$key.pub")

EOF
        until read -rp "Press Enter when the key is added. " && writable; do
            printf 'GitHub says no: %s\nCheck the key is on %s with "Allow write access" ticked.\n' \
                "$(grep -m 1 -i -E 'error|denied' "$WHY" || head -n 1 "$WHY")" "$PRIVATE"
        done
    fi
    sed "/^PATH=/a AGORUNITED_PUBLIC_URL=https://api.github.com/repos/$PRIVATE" \
        "$APP/deploy/agorunited-backup.cron" > /etc/cron.d/agorunited-backup
    run_backup || stop "the backup failed. The lines above say why."
}

# Can the backup user write to the private repository? Clones it the first time.
writable() {
    { [ -d "$BACKUP/clone/.git" ] ||
        as_backup git clone -q "git@github.com:$PRIVATE.git" "$BACKUP/clone"; } 2>"$WHY" &&
        as_backup git -C "$BACKUP/clone" push -q --dry-run origin HEAD:refs/heads/write-test 2>"$WHY"
}

run_backup() {
    as_backup env AGORUNITED_PUBLIC_URL="https://api.github.com/repos/$PRIVATE" "$APP/deploy/backup.sh"
}

check() {
    say "8 of 8: checking"
    local bad=0
    # try DESCRIPTION COMMAND...
    try() {
        local what=$1; shift
        if "$@" >/dev/null 2>&1; then echo "  ok       $what"; else echo "  PROBLEM  $what"; bad=1; fi
    }
    answers() { [ "$(curl -s -m 20 -o /dev/null -w '%{http_code}' "$2")" = "$1" ]; }
    www_moves() {
        # No www address at all is fine too.
        getent ahostsv4 "www.$DOMAIN" >/dev/null || return 0
        [ "$(curl -s -m 20 -o /dev/null -w '%{redirect_url}' "https://www.$DOMAIN/")" = "https://$DOMAIN/" ]
    }
    https_only() { curl -sI -m 20 "https://$DOMAIN/" | grep -qi '^strict-transport-security'; }
    try "the form's service is running"              systemctl is-active agorunited-intake
    try "the front page opens"                       answers 200 "https://$DOMAIN/"
    try "the About page opens"                       answers 200 "https://$DOMAIN/about.html"
    try "http is sent to https"                      answers 301 "http://$DOMAIN/"
    try "browsers are told to use https only"        https_only
    try "www is sent to the plain name"              www_moves
    try "the form is connected"                      answers 405 "https://$DOMAIN/submit"
    try "the certificate can renew itself"           certbot renew --dry-run
    try "the backup reaches GitHub"                  run_backup
    try "the backup is scheduled"                    test -s /etc/cron.d/agorunited-backup
    try "the firewall is on"                         sh -c 'ufw status | grep -q "Status: active"'
    [ ! -e /var/run/reboot-required ] || echo "  note     updates are waiting for a restart: sudo reboot"
    if [ "$bad" = 0 ]; then
        printf '\nALL GOOD. https://%s is live.\n' "$DOMAIN"
    else
        printf '\nSomething above says PROBLEM. Copy this whole screen and ask for help.\n'
        return 1
    fi
}

main() {
    [ "$(id -u)" = 0 ] || stop "start this with sudo."
    [ "$(cd "$(dirname "$0")/.." && pwd)" = "$APP" ] || stop "the repository must be in $APP."
    WHY=$(mktemp); trap 'rm -f "$WHY"' EXIT
    if [ "${1:-}" = check ]; then
        [ -s "$SETTINGS" ] || stop "nothing is installed yet."
        . "$SETTINGS"
        check
        return
    fi
    [ $# = 2 ] || stop "usage: install.sh DOMAIN OWNER/PRIVATE-REPO"
    [[ $1 =~ ^[a-z0-9.-]+\.[a-z]+$ ]] || stop "$1 is not a domain name."
    [[ $2 =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] || stop "$2 is not OWNER/REPOSITORY."
    DOMAIN=$1 PRIVATE=$2
    printf 'DOMAIN=%s\nPRIVATE=%s\n' "$DOMAIN" "$PRIVATE" > "$SETTINGS"
    packages; receiver; pages; web; guard; certificate; backup; check
}

main "$@"
