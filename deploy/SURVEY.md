# Surveying the server before the switch

Do this before [RUNBOOK.md](RUNBOOK.md). Claude Code reads the server and reports what could go wrong.
It changes nothing. The text to paste is in [survey-prompt.txt](survey-prompt.txt).

**The report describes how the server is set up, so do not put it in this public repository.** Paste it
into the private project conversation.

## 1. Check the memory first

On the server:

    free -m

Claude Code needs [4 GB of memory](https://code.claude.com/docs/en/setup#system-requirements). On a
smaller server it can use up what is left, and Linux may then kill the live site or its database to make
room.

- **"total" is below about 3900:** use way A. Claude Code runs on your own computer and reads the server
  over SSH. Nothing is installed on the server.
- **"total" is about 3900 or more:** either way is fine.

Do not add swap or resize the server just for this. Resizing switches the site off for a while.

## 2. Make a login that cannot change anything

Log in to the server the way you usually do and run this. If you log in as root, leave out `sudo`.

    sudo adduser --disabled-password --gecos "" survey
    sudo install -d -m 700 -o survey -g survey /home/survey/.ssh
    sudo install -m 600 -o survey -g survey ~/.ssh/authorized_keys /home/survey/.ssh/authorized_keys

This account is not root and has no `sudo`, so Linux itself stops it from touching the site, nginx or
the certificate. It uses the SSH key you already have. If the last line says the file does not exist, you
log in with a password: run `sudo passwd survey` and give it one of its own.

Creating this account is the only change to the server. Step 5 removes it.

## 3. Start Claude Code

### Way A: on your own computer

Install Claude Code there [if you do not have it](https://code.claude.com/docs/en/setup). Check that the
login works, with the server's address in place of `SERVER`:

    ssh survey@SERVER id

Way A needs a login that does not ask for a password each time. If it asks, set up an SSH key first or
use way B on a large enough server. Then start in an empty folder:

    mkdir survey && cd survey
    claude --permission-mode manual --disallowedTools "Edit,Write,NotebookEdit"

Paste all of [survey-prompt.txt](survey-prompt.txt), and add a last line: `The login is: ssh survey@SERVER`

### Way B: on the server, only with 4 GB or more

    ssh survey@SERVER
    curl -fsSL https://claude.ai/install.sh | bash
    ~/.local/bin/claude --permission-mode manual --disallowedTools "Edit,Write,NotebookEdit,Bash(sudo *),Bash(su *)"

Run the installer as `survey`, not as root. To sign in, press `c` to copy the address it shows and open
it in the browser on your own computer. Then paste all of [survey-prompt.txt](survey-prompt.txt).

### While it runs

It asks before most commands. Choose plain **Yes** each time, not "Yes, and don't ask again". Say no to
anything with `sudo`, `systemctl restart`, `apt install`, `certbot` or `rm` in it. When the report is
finished, type `/copy` to copy it.

## 4. The part only root can read

Run this yourself from your usual login, not through Claude. It only reads. If you log in as root, change
`sudo sh` to `sh`.

    sudo sh <<'END'
    hide() { sed -E 's/([A-Za-z_]*(PASS|SECRET|TOKEN|KEY|PWD|DATABASE_URL)[A-Za-z_]*=)[^ ]*/\1[hidden]/Ig'; }
    echo "== listening programs"; ss -tulpn
    echo "== personal cron jobs"
    for f in /var/spool/cron/crontabs/*; do
      [ -f "$f" ] && echo "-- $f" && grep -v '^#' "$f" | hide
    done
    echo "== number of SSH keys per account"
    getent passwd | cut -d: -f6 | sort -u | while read -r h; do
      k="$h/.ssh/authorized_keys"; [ -s "$k" ] && echo "$k: $(grep -c -E '^[^#]' "$k")"
    done
    echo "== SSH settings"; sshd -T 2>&1 | grep -i -E '^(port|permitrootlogin|passwordauthentication|allowusers|allowgroups) '
    echo "== firewall"
    command -v ufw >/dev/null && ufw status
    command -v nft >/dev/null && nft list ruleset | head -60
    echo "== certificate renewal, last 30 days"; journalctl -u certbot --since -30d --no-pager | tail -20
    echo "== killed for lack of memory"; journalctl -k --no-pager | grep -i -E 'out of memory|oom-kill' | tail -5
    echo "== done"
    END

Look the output over, then paste it after the report.

## 5. Finish

1. Paste the report and the output of step 4 into the project conversation. The fixes and the switch are
   planned there, and nothing goes live without the owner's yes.
2. Remove the account, which also removes Claude Code and its sign-in if you used way B:

       sudo deluser --remove-home survey
