"""A connection check, to tell a broken thing from a slow one.

`python3 -m judge check` calls nothing that costs more than a trifle and says,
step by step, which part of the plumbing works:

  1. Is the key even in the environment?
  2. Can the runner reach api.x.ai at all?
  3. Does the key get past authentication?
  4. Is the configured model available to this key?
  5. Does a tiny completion come back, and how long does it take?
  6. Can the repository token read the public repository with the access the
     job needs?

Each step prints its HTTP status and its timing. The key itself is never
printed, in full or in part. Nothing is created anywhere: the repository step
reads, and the completion step asks for a handful of tokens.

Short timeouts on purpose. A rating is allowed to take twenty minutes because a
reasoning model thinks before it answers; a check that cannot get a word back in
a minute is telling us something else.
"""

import json
import os
import subprocess
import time
import urllib.error
import urllib.request

from judge import publish
from judge.config import ROOT

REACH_TIMEOUT = 20
AUTH_TIMEOUT = 30
PING_TIMEOUT = 120


class Step:
    def __init__(self, name):
        self.name = name
        self.ok = None
        self.detail = ""
        self.seconds = 0.0

    def line(self):
        mark = "ok  " if self.ok else ("FAIL" if self.ok is False else "--  ")
        return f"{mark} {self.name:<34} {self.seconds:6.2f}s  {self.detail}"


def _get(url, headers, timeout):
    """Returns (status, body text, seconds). A refused or timed-out request
    comes back as a status of None and the reason as the body."""
    request = urllib.request.Request(url, method="GET")
    for field, value in headers.items():
        request.add_header(field, value)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace"), \
                time.monotonic() - started
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace"), time.monotonic() - started
    except (urllib.error.URLError, TimeoutError) as error:
        return None, str(error), time.monotonic() - started


def diagnose_reach(status, body, base):
    """What an answer to an unauthenticated GET /models means.

    A refusal is the healthy answer: the host is there and it wants a key. A
    404 means the address itself is wrong, which is exactly what sent the
    owner's first run into a timeout against the old api.x.ai host.
    """
    if status is None:
        return False, (f"no answer: {body}. The runner could not reach {base}, so nothing "
                       "beyond this can be tested."), True
    if status in (401, 403):
        return True, f"HTTP {status}: the host is there and wants a key, which is correct", False
    if status == 404:
        return False, (f"HTTP 404: {base} has no /models, so the ADDRESS is wrong. Correct "
                       "base_url in judge.toml. Everything below will fail for the same reason."), True
    if 200 <= status < 300:
        return True, f"HTTP {status}: the host answered", False
    return False, f"HTTP {status}: {body[:200]}", True


def run(settings, get=None):
    """Returns (report lines, whether everything passed).

    `get` is here so the tests can run the whole check without touching the
    network.
    """
    get = get or _get
    config = settings.section("judge")
    variable = config.get("key_variable", "XAI_API_KEY")
    key = os.environ.get(variable, "").strip()
    base = config.get("base_url", "https://api.grok.com/v1").rstrip("/")
    steps = []

    # 1 ------------------------------------------------------------ the key
    step = Step(f"{variable} is set")
    step.ok = bool(key)
    step.detail = (f"present, {len(key)} characters, never printed" if key
                   else "EMPTY. The job cannot call anything. Add it as a secret.")
    steps.append(step)

    # 2 ------------------------------------------------------------ reachable
    host = base.split("//")[-1].split("/")[0]
    step = Step(f"{host} answers at all")
    status, body, step.seconds = get(f"{base}/models", {}, REACH_TIMEOUT)
    step.ok, step.detail, address_suspect = diagnose_reach(status, body, base)
    steps.append(step)
    reachable = step.ok

    if key and reachable:
        # 3 -------------------------------------------------------- the key works
        step = Step("the key is accepted")
        headers = {"Authorization": f"Bearer {key}"}
        status, body, step.seconds = get(f"{base}/api-key", headers, AUTH_TIMEOUT)
        if status == 200:
            step.ok = True
            try:
                about = json.loads(body)
                step.detail = ("accepted; blocked="
                               f"{about.get('api_key_blocked')}, disabled="
                               f"{about.get('api_key_disabled')}")
            except json.JSONDecodeError:
                step.detail = "accepted"
        elif status in (401, 403):
            step.ok = False
            step.detail = f"HTTP {status}: the key was refused. Check the secret's value."
        elif status is None:
            step.ok = False
            step.detail = f"no answer in {AUTH_TIMEOUT}s: {body}"
        else:
            step.ok = False
            step.detail = f"HTTP {status}: {body[:200]}"
        steps.append(step)

        # 4 -------------------------------------------------------- the model
        model = config["model"]
        step = Step(f"the key can use {model}")
        status, body, step.seconds = get(f"{base}/models/{model}", headers, AUTH_TIMEOUT)
        if status == 200:
            step.ok = True
            step.detail = "the model is available to this key"
        elif status == 404:
            step.ok = False
            step.detail = ("HTTP 404, but so was the step above, so this says nothing about the "
                           "model: fix the address first."
                           if address_suspect else
                           f"HTTP 404: this key has no model called “{model}”. Correct the name "
                           "in judge.toml.")
        elif status is None:
            step.ok = False
            step.detail = f"no answer in {AUTH_TIMEOUT}s: {body}"
        else:
            step.ok = False
            step.detail = f"HTTP {status}: {body[:200]}"
        steps.append(step)

        # 5 -------------------------------------------------------- a tiny call
        if not address_suspect:
            steps.append(_ping(settings, config, base, headers, model))

    # 6 ------------------------------------------------------------ the repository
    steps.append(_repository())

    report = [f"Connection check against {base}. Nothing was created and no rating was made.",
              ""]
    report += [step.line() for step in steps]
    failed = [step for step in steps if step.ok is False]
    report += [""]
    if failed:
        report.append(f"{len(failed)} step(s) failed. The first FAIL above is the thing to fix; "
                      "the ones under it may only be repeating it.")
    else:
        report.append("Every step passed, so the key, the model and the repository token all "
                      "work. A rating that still times out is the model thinking for too long, "
                      "not a broken connection.")
    return report, not failed


def _ping(settings, config, base, headers, model):
    """The smallest real completion: a handful of tokens, with the thinking
    turned down because this measures the connection, not the judgement. It
    costs a fraction of a cent and is not written to the ledger, because it
    rates nothing."""
    step = Step("a tiny completion comes back")
    ask = [{"role": "user", "content": "Reply with the single word: ready"}]
    if config.get("api", "responses") == "chat":
        path, payload = "chat/completions", {
            "model": model, "max_tokens": 16, "temperature": 0,
            "reasoning_effort": "low", "messages": ask,
        }
    else:
        path, payload = "responses", {
            "model": model, "max_output_tokens": 16, "temperature": 0,
            "reasoning": {"effort": "low"}, "input": ask, "store": False,
        }
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{base}/{path}", data=body, method="POST")
    for field, value in {"Content-Type": "application/json", **headers}.items():
        request.add_header(field, value)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=PING_TIMEOUT) as response:
            answer = json.loads(response.read().decode("utf-8", "replace"))
            step.seconds = time.monotonic() - started
            usage = answer.get("usage") or {}
            ticks = usage.get("cost_in_usd_ticks")
            charge = f", billed ${int(ticks) / 10_000_000_000:.6f}" if ticks else ""
            step.ok = True
            step.detail = (f"HTTP {response.status}, "
                           f"{usage.get('output_tokens', usage.get('completion_tokens', '?'))} "
                           f"output tokens{charge}; the API works")
    except urllib.error.HTTPError as error:
        step.seconds = time.monotonic() - started
        step.ok = False
        step.detail = f"HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:200]}"
    except (urllib.error.URLError, TimeoutError) as error:
        step.seconds = time.monotonic() - started
        step.ok = False
        step.detail = (f"no answer in {PING_TIMEOUT}s: {error}. The host answered earlier steps, "
                       "so this is the model or the account, not the network.")
    except json.JSONDecodeError as error:
        step.seconds = time.monotonic() - started
        step.ok = False
        step.detail = f"the answer was not JSON: {error}"
    return step


def _repository():
    """Can the repository token read the public repository, and does it have
    the access the job needs to push a branch? Nothing is created."""
    step = Step("the repository token can push")
    started = time.monotonic()
    try:
        name = publish.remote(ROOT)
    except SystemExit as error:
        step.seconds = time.monotonic() - started
        step.ok = False
        step.detail = f"could not read the git remote: {error}"
        return step
    done = subprocess.run(
        ["gh", "api", f"repos/{name}", "--jq", "{push: .permissions.push, private: .private}"],
        capture_output=True, text=True, check=False,
    )
    step.seconds = time.monotonic() - started
    if done.returncode != 0:
        step.ok = False
        step.detail = (f"{name} could not be read: {done.stderr.strip()[:200]}. Check "
                       "SITE_REPO_TOKEN.")
        return step
    try:
        about = json.loads(done.stdout or "{}")
    except json.JSONDecodeError:
        about = {}
    if about.get("push"):
        step.ok = True
        step.detail = f"{name} is readable and this token may push a branch"
    else:
        step.ok = False
        step.detail = (f"{name} is readable but this token may not push, so no pull request can "
                       "be opened. Give SITE_REPO_TOKEN write access to that repository.")
    return step
