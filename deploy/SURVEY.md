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

## 2. Start Claude Code

### Way A: on your own computer

Install Claude Code there [if you do not have it](https://code.claude.com/docs/en/setup). It uses the
login you already have; no new user or key is needed. Put your usual login in place of `root@SERVER` and
check that this works without asking for a password:

    ssh root@SERVER id

**If it asks for a password or passphrase,** Claude Code cannot type it. On a Mac or Linux, open a
connection yourself first, and leave that window open until the survey is done:

    ssh -M -S ~/.ssh/survey.sock root@SERVER

The login to give Claude is then `ssh -S ~/.ssh/survey.sock root@SERVER`. This does not work in Windows'
own ssh; use WSL there.

Start in an empty folder:

    mkdir survey && cd survey
    claude --permission-mode manual --disallowedTools "Edit,Write,NotebookEdit"

Paste all of [survey-prompt.txt](survey-prompt.txt), and add a last line: `The login is: ssh root@SERVER`

### Way B: on the server, only with 4 GB or more

    curl -fsSL https://claude.ai/install.sh | bash
    ~/.local/bin/claude --permission-mode manual --disallowedTools "Edit,Write,NotebookEdit"

Log in the way you usually do, then run the two lines above. An ordinary user is better than root if you
have one. To sign in, press `c` to copy the address it shows and open
it in the browser on your own computer. Then paste all of [survey-prompt.txt](survey-prompt.txt).

### While it runs

It asks before most commands. With a root login those questions are the real safeguard, because nothing
else would stop a wrong command. Choose plain **Yes** each time, not "Yes, and don't ask again". Say no to
anything that contains `systemctl` with `restart`, `reload`, `stop` or `disable`, or `apt install`,
`certbot renew`, `rm`, or anything that changes DNS or mail. Reading a certbot file or log is fine. When the report is finished, type `/copy` to copy it.

## 3. Finish

Paste the report into the project conversation. The fixes and the switch are planned there, and nothing
goes live without the owner's yes.

If you used way B, type `/logout` in Claude Code, then remove it:

    rm -f ~/.local/bin/claude
    rm -rf ~/.local/share/claude ~/.claude ~/.claude.json
