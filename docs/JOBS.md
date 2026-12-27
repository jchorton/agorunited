# The screening and judging jobs

Two jobs. The daily one screens what has been submitted and rates what is new.
The monthly one rates every open approach again. Both leave text files and a
pull request; the owner's merge is the only thing that makes anything public.

Nothing here has been run against a paid API yet. Everything below has been run
end to end against the offline provider, which calls nobody.

    python3 -m judge screen      # the daily run
    python3 -m judge recheck     # the monthly run
    python3 -m judge estimate    # what a submission costs, no API call
    python3 -m judge spend       # what this month has cost so far

## Where it runs, and what it can reach

The jobs run **off the server**. They have no login to the droplet, no shell on
it, and no way to reach it. The submission queue reaches them only through the
private repository that the droplet pushes to every six hours.

They hold two things and nothing else:

- the model API key, from the environment, never from a file in this repository;
- a repository token scoped to `jchorton/agorunited`, for the branch and the
  pull request.

They write to three places: a branch of this public repository, the queue's own
statuses and decision records in the private repository, and the spend ledger
in the private repository. They never write to `main`, never to the live site,
and never to the server.

    python3 -m judge screen --work ../agorunited-submissions

`--work` is a checkout of the private repository. `--no-pr` writes the files
and commits nothing, which is how to look before anything is pushed. Without it
the job checks out a fresh branch in the working copy it is run from, so run it
somewhere with nothing uncommitted in it.

## Changing the model, or the company

One file: `judge.toml`.

    [judge]
    provider = "xai"          # a module name in judge/providers/
    model = "grok-4.7"
    key_variable = "XAI_API_KEY"

To move the judge to Anthropic, change those three lines and put the key in
`ANTHROPIC_API_KEY`. To try one run on another model without editing anything,
`--provider` and a model in the config override for that run. Nothing in the
judging logic knows which company answers.

To add a company nobody has written an adapter for yet, write
`judge/providers/<name>.py` with a class called `Adapter` that takes a settings
dict and has one method:

    def complete(self, instructions, data, max_output_tokens) -> Reply

and name it in `judge.toml`. There is nothing else to register. Add the new
model's prices under `[prices."<model>"]` in the same file, or the job stops
rather than spend money it cannot count.

**The two arguments must stay apart.** `instructions` goes wherever that
provider puts a system prompt; `data` goes in a user turn. Never concatenate
them. The whole defence against a submission talking to the judge rests on that.

**What the judge is told is not in the code.** It is `judge/prompts/judge.txt`,
word for word the rubric's section 8. Changing it changes what every rating
means and so what the ranking means, and the design document reserves that
change for the owner. The test suite fails if that text turns up inside a
Python file.

## What a run does

The judge is given the brief's header as well as its body, and where a brief
names a parent, that parent's goal and conditions too. Without them the judge
cannot apply the rubric's cap on a dependency's impact and flags a brief as
incomplete for conditions that live one level up — which is exactly what the
first real rating did.

Daily, for each submission waiting, at most three calls:

1. **The screen.** Publish, reject or hold, on the rubric's grounds and nothing
   else. A rejection or a hold stops here, so most of the money goes on
   submissions that are actually published. Rejections are not published: the
   reason is written to `decisions/` in the private repository.
2. **The uniqueness check**, against an index of one line per published
   approach — id, candidate, route, claim — not the full text of the site. A
   duplicate is linked, never deleted, and the submitter is credited on the
   approach it duplicates.
3. **The first rating**, by the judge's instructions, given the brief and the
   approach and nothing else.

**Change proposals are not screened and not rated.** A proposal that arrives
through the form is listed in the daily report, with its reference and its
title, and left waiting. Accepting or rejecting one is the owner's alone. With
`--notice-file` the run writes that list to a file, and the daily workflow mails
the alerts mailbox when it is not empty, so a proposal cannot sit in the queue
with nobody told. The owner answers it with a numbered file in
`content/proposals/`.

When either job opens a pull request, `--pr-file` writes its address and one line
on what it holds, and the workflow mails that to the alerts mailbox. GitHub does
not send its own notice, because the pull request is opened with the owner's
token. That is one message per run that opens one; with the proposal and failure
notices a daily run sends three at most, against the mailbox's 50 a day.

Monthly: every open approach again, from the top of the ranking down, blind to
its own earlier ratings, with a short second call asking why the bands moved
where they did move. Ratings are appended; nothing is ever overwritten.

## The ceiling

xAI documents no per-key spending cap, so the job counts its own money. Every
call is written to `state/spend.jsonl` in the private repository with its tokens
and its cost, and before each call the worst case that call could cost is
checked against what is left of the month.

When there is not enough left, the run **stops**. It queues what it missed, and
next month's run takes the queue first. It does not switch to a cheaper model
and does not shorten the rubric: a rating made under different instructions is
not the same measurement as the ones above it on the page, and the rating
history is the one thing on this site that has to stay trustworthy. A paused
recheck changes nothing a visitor can see except a date.

If the queue has not cleared in three months, the run exits 3 and the workflow
mails the alerts mailbox with what clearing it would cost. The answer to that is
to raise the ceiling for one month or to accept older dates on the page.

The ceiling is in `judge.toml`:

    [spend]
    monthly_ceiling = 25.00
    reserve = 0.50
    alert_after_months = 3

## What a submission costs

Measured by `python3 -m judge estimate` against the longest approach and brief
on the site, at xAI's list prices for `grok-4.7` as read on 2026-12-26
($2.00 per million input tokens, $6.00 per million output):

A reasoning model's thinking is billed as output and, per xAI's documentation,
does not count against the answer's cap. The first real rating, on 2026-12-27,
billed **$0.1058** for one recheck — the rating plus the short "why did the
bands move?" call — against the $0.03 estimated before any real call had been
made. `reasoning_tokens` in `judge.toml` is now 12,000 for the judge, which
reproduces that figure within half a cent.

| What | Tokens in | Tokens out | Cost |
|---|---|---|---|
| Screen | 2,945 | 6,140 | $0.043 |
| Uniqueness check | 2,600 | 6,120 | $0.042 |
| First rating | 4,021 | 12,420 | $0.083 |
| "Why did the bands move?" | 469 | 3,060 | $0.019 |

- Screened and rejected or held: **$0.043**
- Screened, checked and rated: **$0.167**
- One monthly recheck of one approach: **$0.102**, of which the "why did the
  bands move?" call is about two cents, or a fifth. It is only asked when the
  bands actually moved, and it is what makes a changed rating accountable, so it
  earns its keep; `reasoning_effort` could be lowered for that call alone
  without touching the judge, if it ever matters.

So $25 a month is of the order of **150 published submissions or 245
rechecks**, and the $7 of credit on the owner's xAI account covers about **40
published submissions**. A full monthly recheck of the site as it stands — four
approaches — costs about **40 cents**.

The screening figure is still an assumption: no submission has been screened for
real yet, and `reasoning_tokens` under `[screen]` is a guess between the old
figure and the measured one. Correct it from the ledger after the first real
screening run.

Run `estimate` again after changing a model, a price or a prompt. The figures
come from the same arithmetic the ceiling is enforced with, so they cannot
drift apart from it.

## Submitted text is data

Everything a stranger wrote passes through `judge/data.py` on its way to a model
and every answer passes back through it. The defences, in order:

1. **Submitted text never enters the instructions.** The adapter takes them as
   two arguments and every provider keeps them in separate turns. There is no
   place in the code where a submission could become part of a prompt.
2. **Invisible characters are stripped** — control codes, direction overrides,
   the Unicode tag block — using intake's own cleaner, so text that hides from a
   human reader but not from a model cannot get through.
3. **Headings were demoted at intake**, so nobody can write a `## Ratings`
   section the site's build would read as real.
4. **Each block of data is fenced with a random marker** generated for that one
   call. A submission cannot close a block whose name it cannot guess, and a
   line that looks like a marker is defanged before it goes.
5. **Every answer is parsed as strict JSON against a fixed schema.** Bands must
   be one of the listed values, free text is length-capped, unknown fields are
   dropped, and an id is kept only if it was in the index that was sent. A
   malformed answer is an error, never a default: the submission is held, not
   published.
6. **Nothing a model returns is used as a file name, a path, a shell argument,
   a URL or an id.** Those come from the job's own data. Numbers and file names
   are worked out from what is already in `content/`.
7. **No model in these jobs has a tool, a search or anything to fetch,** and the
   jobs never follow a link from a submission.
8. **A submission that addresses the judge is rated and then held for the
   owner**, never published quietly — whether the model noticed it and set the
   rubric's `addressed_the_judge` flag, or the job's own pattern check did.
9. **The judge is not told whose model wrote the submission.** The model line
   and the display name are removed from the judge's copy; the prompt and the
   search path stay, because they are evidence about the reasoning.
10. **Email addresses are not in the queue at all.** Intake puts them in
    `contacts/`, which these jobs never read, and a file that would publish
    something that looks like an address is refused before it is written.

The worst a successful injection can do is produce one wrong rating or one
wrong flag, in a pull request, which a person reads before anything is public.

## Putting it on a schedule

`deploy/judge-daily.yml` and `deploy/judge-monthly.yml` belong in the **private**
repository as `.github/workflows/`. They need four secrets there:

- `XAI_API_KEY` — the model key. Set a spending alert on the xAI account as
  well; the job's ceiling is the real control, but two is better than one.
- `SITE_REPO_TOKEN` — a token that can push a branch and open a pull request on
  `jchorton/agorunited`, and nothing else.
- `SMTP_HOST`, `ALERTS_ADDRESS`, `ALERTS_PASSWORD` — already there for the
  backup alarm; reused so a failed run reaches the alerts mailbox.

### The address

xAI's API is at `https://api.grok.com/v1`. The old `api.x.ai` host answers 404
on every path, which is what the first real run hit — not a bad key, not a bad
model name. The address is `base_url` in `judge.toml`, read by the adapter and
by the check, so moving again is one line and no code change.

`api = "responses"` uses xAI's current API. Its Chat Completions endpoint is
marked deprecated — "legacy endpoint, limited updates", documented as
delivering worse results — and `api = "chat"` still speaks it, as a way back if
the newer one disagrees with us.

Nothing is stored on xAI's side: the job sends `store: false`, because a
submission is not ours to leave lying about and no call of ours continues
another.

### When something does not work

    python3 -m judge check

Six steps, each with its HTTP status and its timing, and it costs a fraction of
a cent: is the key in the environment, does api.x.ai answer at all, is the key
accepted, is the configured model available to that key, does a tiny completion
come back, and can the repository token read the public repository with the
access a pull request needs. The key is never printed. Nothing is created. Both
workflows have a **check_only** option that runs this and nothing else, so one
run says which part is broken.

### Why a rating is allowed twenty minutes

grok-4.7 is a reasoning model: it thinks before it says anything, xAI advises a
client timeout of at least 900 seconds and 1,800 for long runs, and advises
streaming. The adapter streams by default, `timeout_seconds` is 1,200, and the
workflows allow the job two hours (daily) and five (monthly). A rating that
takes fifteen minutes is not a fault.

`reasoning_effort` is set explicitly in `judge.toml`, at grok-4.7's own default
of `high`. It is deliberately not lowered: how much the judge thinks changes
what a rating means, and the rubric forbids degrading the judge to save money.

### Proving a new install

A dry run proves the plumbing. It does not prove the API key, the repository
token or that a pull request can be opened, because it calls nobody. Neither
does an ordinary recheck on a site whose ratings are already dated this month:
there is nothing due, so no model is called, and the run says so in capitals
rather than going quietly green.

To test the real thing, run the monthly recheck with **force** on, `dry_run`
off, and `limit` 1. That rates one approach again with the real model, counts it
against the ceiling, and ends in a pull request you can read and close. It costs
about a penny.

A run that could not call the model, or that pushed a branch but could not open
the pull request, fails: the bookkeeping is saved first, then the run exits
non-zero. A green run means the run did what it was asked to.

Both workflows have a `dry_run` option that runs the offline provider and
commits nothing. **Use it first: a dry run needs no secrets at all.** Reading
the site repository uses the run's own token, because that repository is public;
`SITE_REPO_TOKEN` is only what lets a real run push a branch. With no mailbox
secrets, a run that would have sent mail prints it in the log instead. A private
repository the droplet has not pushed to yet has no `queue/` directory, which is
not an error either: the run reports that nothing is waiting.

## Trying it without spending anything

    python3 -m judge screen --provider offline --script answers.json --no-pr --work /tmp/sub

`answers.json` is a list of JSON answers handed out in order. With no script the
offline provider refuses everything, so a job left pointed at it by accident
cannot publish. The test suite runs the whole thing this way:

    python3 -m unittest discover tests
