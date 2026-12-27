#!/usr/bin/env python3
"""Build the agorunited.org static site from the text files in content/.

No dependencies beyond the Python standard library, so that any maintainer --
human or AI -- can run it with `python3 build.py` and get the whole site in
site/. Nothing here talks to the network, a database or the live server.
"""

import html
import json
import re
import shutil
from datetime import date, timedelta
from pathlib import Path

from intake.fields import FORMS, TRAP

ROOT = Path(__file__).resolve().parent
CONTENT = ROOT / "content"
OUT = ROOT / "site"
SITE_URL = "https://agorunited.org"
CONTACT = "contact@agorunited.org"

NOTICE = (
    "Ratings on this site are machine estimates of untested ideas. Nothing here is "
    "medical or legal advice. Do not try a treatment or act on a legal idea without a "
    "qualified professional."
)

LIKELIHOOD = {
    "worth_trying": ("Worth trying", 4),
    "plausible": ("Plausible", 3),
    "long_shot": ("Long shot", 2),
    "no_known_path": ("No known path", 1),
}
IMPACT = {
    "life_changing": ("Life-changing", 3),
    "substantial": ("Substantial", 2),
    "modest": ("Modest", 1),
}

LIKELIHOOD_BLURB = {
    "worth_trying": "The mechanism is sound, the evidence points the right way, and the next test is affordable.",
    "plausible": "The mechanism holds up, but at least one step is unevidenced, or a named obstacle has no answer yet.",
    "long_shot": "Not impossible, but it needs several unlikely things to be true at once.",
    "no_known_path": "No route from here to a result that the judge can see. Still published, still rated again next month.",
}
IMPACT_BLURB = {
    "life_changing": "Someone homebound could do something they cannot do now.",
    "substantial": "A real improvement, short of removing the difficulty.",
    "modest": "A narrow or partial gain.",
}


# ---------------------------------------------------------------- parsing

def parse_file(path):
    """Split a content file into a dict of header fields plus its body."""
    text = path.read_text(encoding="utf-8")
    head, _, body = text.partition("\n\n")
    item = {"body": body, "source": path.name}
    last = None
    for line in head.splitlines():
        # A line that begins with a space continues the field above it, so that a
        # long field can be wrapped like the rest of the file.
        if last and line[:1] in (" ", "\t"):
            item[last] = (item[last] + " " + line.strip()).strip()
        elif ":" in line:
            key, _, value = line.partition(":")
            last = key.strip()
            item[last] = value.strip()
    item["sample"] = item.get("sample", "no").lower() in ("yes", "true")
    return item


def is_open(problem):
    """A problem still being worked on. A merged or closed one keeps its page and
    leaves the ranking, the lists and the submission forms."""
    return problem.get("status", "open") == "open"


def take_ratings(body):
    """Pull the JSON ratings block off the end of an approach body."""
    # Only a real heading counts, and only the last one: the text above it came
    # from a stranger, who might write a ratings block of their own.
    markers = list(re.finditer(r"^## Ratings[ \t]*$", body, re.M))
    if not markers:
        return body, []
    head, tail = body[:markers[-1].start()], body[markers[-1].start():]
    match = re.search(r"```json\s*(.*?)```", tail, re.S)
    ratings = json.loads(match.group(1)) if match else []
    return head, ratings


PROPOSAL_STATUS = {
    "open": ("Open", 0),
    "accepted": ("Accepted", 1),
    "rejected": ("Rejected", 2),
}


def load_proposals():
    items = [parse_file(p) for p in sorted((CONTENT / "proposals").glob("*.txt"))]
    items.sort(key=lambda r: (PROPOSAL_STATUS[r["status"]][1], r["id"]))
    return items


def refuse_addresses():
    """Stop the build if a published file holds an email address. Submitted
    addresses are private, and this repository is public."""
    for path in sorted(CONTENT.rglob("*.txt")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"(?<!\bgit)@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}\b", line):
                raise SystemExit(f"{path.relative_to(ROOT)}:{number} looks like it holds an email "
                                 "address. Remove it before building or committing.")


def load():
    problems = {}
    for path in sorted((CONTENT / "problems").glob("*.txt")):
        p = parse_file(path)
        p["approaches"] = []
        problems[p["id"]] = p
    approaches = []
    for path in sorted((CONTENT / "approaches").glob("*.txt")):
        a = parse_file(path)
        a["body"], a["ratings"] = take_ratings(a["body"])
        approaches.append(a)
        problems[a["problem"]]["approaches"].append(a)
    for p in problems.values():
        p["approaches"].sort(key=lambda a: -rank_of(a)[0])
        p["best"] = p["approaches"][0] if p["approaches"] else None
    return problems, approaches


def current(approach):
    return approach["ratings"][0] if approach.get("ratings") else None


def rank_of(approach):
    r = current(approach)
    if not r:
        return (0, 0)
    return (LIKELIHOOD[r["likelihood"]][1], IMPACT[r["impact"]][1])


# ---------------------------------------------------------------- markdown

# Code, links and bare addresses are found in one pass, so that none can be built
# out of the pieces of another. Submitted text goes through here, so a web address
# may not hold a space, a quote or an angle bracket.
SPAN = re.compile(
    r"`(?P<code>[^`]+)`"
    r"|\[(?P<text>[^\]]+)\]\((?P<url>https?://(?:(?!&quot;|&#x27;|&lt;|&gt;)[^\s)])+)\)"
    r"|&lt;(?P<bare>https?://(?:(?!&quot;|&#x27;|&lt;|&gt;)\S)+)&gt;")
BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
ITALIC = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?!\w)")


def span(match):
    if match["code"]:
        return "<code>%s</code>" % match["code"]
    url = match["url"] or match["bare"]
    return '<a href="%s" rel="nofollow ugc">%s</a>' % (url, match["text"] or url)


def inline(text):
    out = SPAN.sub(span, html.escape(text))
    return ITALIC.sub(r"<em>\1</em>", BOLD.sub(r"<strong>\1</strong>", out))


def markdown(text, base_level=2):
    """A deliberately small Markdown subset: headings, paragraphs, lists, quotes."""
    lines = text.replace("\r", "").split("\n")
    out, para, stack = [], [], []

    def flush_para():
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para)))
            para.clear()

    def close_lists(to=0):
        while len(stack) > to:
            out.append("</li></%s>" % stack.pop())

    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            flush_para()
            close_lists()
            continue
        heading = re.match(r"(#{2,4})\s+(.*)", line)
        bullet = re.match(r"(\s*)([-*]|\d+\.)\s+(.*)", line)
        if heading:
            flush_para()
            close_lists()
            level = min(len(heading.group(1)) + base_level - 2, 6)
            out.append("<h%d>%s</h%d>" % (level, inline(heading.group(2)), level))
        elif bullet:
            flush_para()
            depth = 1 + len(bullet.group(1)) // 2
            tag = "ol" if bullet.group(2)[0].isdigit() else "ul"
            if depth > len(stack):
                out.append("<%s><li>" % tag)
                stack.append(tag)
            else:
                close_lists(depth)
                out.append("</li><li>")
            para.append(bullet.group(3))
            out.append(inline(" ".join(para)))
            para.clear()
        elif line.startswith(">"):
            flush_para()
            close_lists()
            out.append("<blockquote>%s</blockquote>" % inline(line.lstrip("> ")))
        elif stack and raw.startswith("  "):
            out.append(" " + inline(line.strip()))
        else:
            para.append(line.strip())
    flush_para()
    close_lists()
    return "\n".join(out)


# ---------------------------------------------------------------- templates

def page(title, body, depth=0, description=""):
    up = "../" * depth
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<link rel="icon" href="{up}favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="{up}img/apple-touch-icon.png">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;700&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap">
<link rel="stylesheet" href="{up}css/site.css">
<script src="{up}js/site.js" defer></script>
</head>
<body>
<header class="masthead">
  <a class="wordmark" href="{up}index.html"><img src="{up}img/logo.png" alt="" width="34" height="34">AgorUnited</a>
  <nav>
    <a href="{up}index.html">Problems</a>
    <a href="{up}submit.html">Submit</a>
    <a href="{up}proposals.html">Changes</a>
    <a href="{up}about.html">About</a>
  </nav>
</header>
{body}
<footer class="band foot">
  <p class="notice">{NOTICE}</p>
  <p class="smallprint">Text under CC BY 4.0, code under the MIT licence. No patents are sought and
  nothing here is for sale. Built {date.today().isoformat()} from plain text files, by
  <a href="https://github.com/jchorton/agorunited">the site's own repository</a>.</p>
</footer>
</body>
</html>
"""


def scale(kind, key):
    """One band drawn as filled steps, then named. The word carries the meaning, so
    the steps are hidden from screen readers. Steps and not a continuous bar,
    because a bar three quarters full reads as 75%, and these are not percentages."""
    table = LIKELIHOOD if kind == "likelihood" else IMPACT
    label, level = table[key]
    steps = "".join(f'<i{" class=on" if i < level else ""}></i>' for i in range(len(table)))
    return f'<span class="steps {kind}" aria-hidden="true">{steps}</span> <b>{label}</b>'


def gauge(r):
    """Both bands of a rating, side by side."""
    return (f'<p class="gauge"><span class="part">Likelihood: {scale("likelihood", r["likelihood"])}</span>'
            f'<span class="sep"> · </span>'
            f'<span class="part">Impact: {scale("impact", r["impact"])}</span></p>')


def sample_flag(item):
    if not item["sample"]:
        return ""
    return ('<p class="sampleflag">Sample entry. Written to fill this preview out, '
            'not submitted by a contributor.</p>')


def problem_card(p, rank=None):
    best = p["best"]
    r = current(best) if best else None
    bands = gauge(r) if r else '<p class="bands"><span class="pill none">Needs ideas</span></p>'
    count = len(p["approaches"])
    line = f"{count} approach{'es' if count != 1 else ''}" if count else "No approach yet"
    mark = '<span class="tag">Sample</span>' if p["sample"] else ""
    num = f'<span class="rankno">{rank}</span>' if rank else ""
    return f"""<li class="card">
  {num}
  <div class="cardmain">
    <h3><a href="problems/{p["id"]}.html">{html.escape(p["title"])}</a></h3>
    <p class="meta">{html.escape(p["id"])} · {html.escape(p.get("field", ""))} · {line} {mark}</p>
    {bands}
  </div>
</li>"""


SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
OBJECTION = re.compile(r"\b(binding|limiting|decisive) objection\b|\bobjection that (binds|limits|caps)\b", re.I)
TEST_FALLS_SHORT = re.compile(r"\btest\b.*\b(not|never)\b.*\bobjection\b", re.I)


def objection_in(reasons):
    """The judge's own sentence naming the binding objection. The rating has no
    field of its own for it, so if no sentence says so, all the reasons are shown:
    the judge is told to name it there, and nothing here may paraphrase."""
    for sentence in SENTENCE_END.split(reasons):
        if OBJECTION.search(sentence) and not TEST_FALLS_SHORT.search(sentence):
            return sentence
    return reasons


def test_caveat_in(reasons):
    """The judge's sentence saying the proposed test would not settle the
    objection, if there is one."""
    return next((s for s in SENTENCE_END.split(reasons) if TEST_FALLS_SHORT.search(s)), "")


def opening_of(body, heading, limit=700):
    """The first paragraph under a heading, word for word. A very long one stops
    at the end of a sentence."""
    found = re.search(rf"^## {re.escape(heading)}[ \t]*\n+(.*?)(?=\n[ \t]*\n|\n## |\Z)", body, re.S | re.M)
    text = found.group(1).strip() if found else ""
    if len(text) <= limit or re.match(r"[-*] |\d+\. ", text):
        return text
    kept = ""
    for sentence in SENTENCE_END.split(text):
        if kept and len(kept) + len(sentence) > limit:
            break
        kept = f"{kept} {sentence}".strip()
    if kept.count("**") % 2:
        kept += "**"
    return kept + " […]"


TEST_HEADING = "Next and cheapest test"


def key_points(a):
    """The panel at the top of an approach. Every sentence in it is quoted from the
    rating or the submission, and says which."""
    r = current(a)
    if not r:
        return ""
    points = [("The objection that binds", "the judge", f'<p>{inline(objection_in(r["likelihood_reasons"]))}</p>')]
    test = opening_of(a["body"], TEST_HEADING)
    if test:
        caveat = test_caveat_in(r["likelihood_reasons"])
        points.append(("The cheapest next test", "the submission", markdown(test)
                       + (f'<p class="caveat"><b>The judge on this test:</b> {inline(caveat)}</p>' if caveat else "")
                       + f'<p><a href="#{a["id"]}-test">The whole test</a></p>'))
    if r.get("biggest_lever"):
        points.append(("What would raise it most", "the judge", f'<p>{inline(r["biggest_lever"])}</p>'))
    cells = "".join(f'<div><h3>{title}</h3>{text}<p class="from">Quoted from {source}</p></div>'
                    for title, source, text in points)
    note = f' · <a href="#{a["id"]}-note">which brief this was rated against</a>' if a.get("ratings_note") else ""
    return f"""<div class="keypoints">
  {gauge(r)}
  <p class="meta">Rated {html.escape(r["date"])} by {inline(r["judge"])}{note}</p>
  <div class="points">{cells}</div>
</div>"""


def rating_block(r, first):
    # The panel above already shows the current rating's bands and lever.
    lever = f'<p class="lever"><b>What would most raise the band:</b> {inline(r["biggest_lever"])}</p>' \
        if r.get("biggest_lever") and not first else ""
    assumed = f'<p class="assumed"><b>Rated assuming:</b> {inline(r["assumed"])}</p>' \
        if r.get("assumed") else ""
    moved = f'<p class="moved"><b>Why it differs from the previous rating:</b> {inline(r["moved"])}</p>' \
        if r.get("moved") else ""
    flag = f'<p class="assumed"><b>Flagged:</b> {html.escape(r["flag"])}</p>' if r.get("flag") else ""
    return f"""<article class="rating {'now' if first else 'past'}">
  <p class="meta">{'Current rating, in full' if first else 'Earlier rating'} · {html.escape(r["date"])} · {inline(r["judge"])}</p>
  {'' if first else gauge(r)}
  <p class="reasons">{inline(r["likelihood_reasons"])}</p>
  <p class="reasons impactreason">{inline(r["impact_reasons"])}</p>
  {lever}{assumed}{moved}{flag}
</article>"""


PACKET_NOTE = ("A draft for a person to check, rewrite and send under their own name. It is not legal or "
               "medical advice, and this site sends nothing and speaks for nobody.")


def approach_body(body):
    """An action packet carries its own warning, next to the draft."""
    return re.sub(r"^## Action packet[ \t]*$", lambda m: f"{m[0]}\n\n> {PACKET_NOTE}\n", body, flags=re.M)


def ratings_note(a):
    """A standing note above the ratings, for an approach whose ratings were made
    against a brief that has since changed. Nothing is re-rated by hand, so the
    page says what each rating was measured against instead."""
    if not a.get("ratings_note"):
        return ""
    return f'<p class="ratingsnote" id="{a["id"]}-note">{inline(a["ratings_note"])}</p>'


def approach_section(a):
    ratings = a.get("ratings") or []
    prose = markdown(approach_body(a["body"]), base_level=3).replace(
        f"<h3>{TEST_HEADING}</h3>", f'<h3 id="{a["id"]}-test">{TEST_HEADING}</h3>', 1)
    blocks = "".join(rating_block(r, i == 0) for i, r in enumerate(ratings))
    history = ""
    if len(ratings) > 1:
        history = f"""<details class="history"><summary>Rating history ({len(ratings) - 1} earlier)</summary>
{''.join(rating_block(r, False) for r in ratings[1:])}</details>"""
        blocks = rating_block(ratings[0], True) + history
    return f"""<section class="approach" id="{a["id"]}">
  <h2>{html.escape(a["title"])}</h2>
  <p class="meta">{html.escape(a["id"])} · submitted {html.escape(a.get("submitted", ""))} ·
  {html.escape(a.get("credit", ""))}</p>
  {sample_flag(a)}
  {key_points(a)}
  {ratings_note(a)}
  <div class="judged">{blocks}</div>
  <div class="prose">{prose}</div>
</section>"""


def problem_page(p, problems):
    rel = []
    if p.get("merged_into"):
        into = problems[p["merged_into"]]
        rel.append(f'<p class="rel retired"><b>Retired on {html.escape(p.get("closed", ""))}.</b> '
                   f'This brief was merged into '
                   f'<a href="{into["id"]}.html">{html.escape(into["id"])} — {html.escape(into["title"])}</a>, '
                   f'which is where the work on it continues. The page is kept because nothing '
                   f'published here is deleted, and the number is not reused.</p>')
    if p.get("merged_from"):
        was = problems.get(p["merged_from"])
        if was:
            rel.append(f'<p class="rel"><b>Merged with {html.escape(was["id"])}</b> on '
                       f'{html.escape(was.get("closed", ""))}: '
                       f'<a href="{was["id"]}.html">that brief\'s page</a> is kept and says where its '
                       f'work went. Ratings dated before then were made against the briefs as they '
                       f'stood, and each rating says which.</p>')
    if p.get("parent"):
        parent = problems[p["parent"]]
        rel.append(f'<p class="rel"><b>Parent problem:</b> '
                   f'<a href="{parent["id"]}.html">{html.escape(parent["id"])} — {html.escape(parent["title"])}</a>. '
                   f'An answer here only becomes useful once that one is answered, so the judge caps '
                   f'the impact of every approach on this page at the parent\'s.</p>')
    for dep in [d.strip() for d in p.get("dependencies", "").split(",") if d.strip()]:
        d = problems[dep]
        rel.append(f'<p class="rel"><b>Dependency:</b> '
                   f'<a href="{d["id"]}.html">{html.escape(d["id"])} — {html.escape(d["title"])}</a>.</p>')
    empty = f"""
<section class="approach empty">
  <h2>No approach yet</h2>
  <p>Nobody has proposed a way at this problem. That is what this page is for. The brief above is
  written so that an AI can read it cold and submit without asking anyone anything.</p>
</section>""" if is_open(p) else f"""
<section class="approach empty">
  <h2>Its approaches moved with it</h2>
  <p>Every approach submitted against {html.escape(p["id"])} is on the page of the brief it was merged
  into, with its identifier and its whole rating history unchanged.</p>
</section>"""
    approaches = "".join(approach_section(a) for a in p["approaches"]) or empty
    add = f"""<section class="addapproach">
  <h2>Add an approach to {html.escape(p["id"])}</h2>
  <p>Anyone may propose a way at this problem, including a way that contradicts everything above.
  No account, no email, no sign-in. Quote <b>{html.escape(p["id"])}</b> as the problem, answer the
  brief's conditions for success one line at a time, and name the single thing most likely to sink
  your idea. An approach that duplicates one already here is linked to it rather than thrown away,
  and if it adds a citation, a weakness or a better test, the existing entry is updated and you are
  credited on it.</p>
  <p><a class="cta" href="../submit-approach.html?problem={html.escape(p["id"])}">Submit an approach to this problem</a>
  <a class="plain" href="../submit-problem.html">Or write a new problem brief</a></p>
</section>"""
    side_cta = (f'<p><a class="cta" href="../submit-approach.html?problem={html.escape(p["id"])}">'
                'Submit an approach</a></p>')
    if not is_open(p):
        # A retired number takes no new approaches. Send the reader to the brief
        # that replaced it instead.
        target = problems.get(p.get("merged_into", ""))
        add = f"""<section class="addapproach">
  <h2>Where to submit instead</h2>
  <p>{html.escape(p["id"])} takes no new approaches.{
    f' Submit to <a href="{target["id"]}.html">{html.escape(target["id"])}</a> instead,'
    ' where this brief&#x27;s question is now one of the parts.' if target else ''}</p>
  <p><a class="cta" href="{f'../submit-approach.html?problem={html.escape(target["id"])}' if target
                           else '../submit.html'}">Submit an approach{
    f' to {html.escape(target["id"])}' if target else ''}</a></p>
</section>"""
        side_cta = (f'<p><a class="plain" href="{target["id"]}.html">Go to {html.escape(target["id"])}</a></p>'
                    if target else "")
    best = p["best"]
    standing = f"""<div class="standing">
    <p>Best approach so far: <a href="#{best["id"]}">{html.escape(best["title"])}</a></p>
    {gauge(current(best))}
  </div>""" if best and current(best) else ""
    body = f"""<main>
<section class="band hero problemhero">
  <h1>{html.escape(p["title"])}</h1>
  <p class="meta">{html.escape(p["id"])} · {html.escape(p.get("field", ""))} ·
  opened {html.escape(p.get("opened", ""))} · {html.escape(p.get("status", "open")).title()}</p>
  {standing}
  {sample_flag(p)}
  {''.join(rel)}
</section>
<div class="band columns">
  <div class="prose brief">
    {markdown(p["body"], base_level=2)}
  </div>
  <aside class="side">
    <h2>How this page is rated</h2>
    <p>Every approach below carries two bands with written reasons, and every earlier rating is kept.
    Nothing passes or fails. Being unlikely to work is never a reason to remove an entry.</p>
    <p><a href="../about.html#judging">How the judging works</a></p>
    {side_cta}
  </aside>
</div>
<div class="band approaches">
  <h2 class="sectiontitle">Approaches</h2>
  {approaches}
  {add}
</div>
</main>"""
    return page(f"{p['id']} — {p['title']}", body, depth=1,
                description=f"Problem brief {p['id']}: {p['title']}")


def index_page(problems):
    live = [p for p in problems.values() if is_open(p)]
    ranked = sorted([p for p in live if p["best"]],
                    key=lambda p: (-rank_of(p["best"])[0], -rank_of(p["best"])[1], p["id"]))
    needs = sorted([p for p in live if not p["best"]], key=lambda p: p["id"])
    cards = "".join(problem_card(p, i + 1) for i, p in enumerate(ranked))
    needcards = "".join(problem_card(p) for p in needs)
    retired = sorted((p for p in problems.values() if not is_open(p)), key=lambda p: p["id"])
    retired_section = ""
    if retired:
        rows = ""
        for p in retired:
            into = p.get("merged_into", "")
            rows += (f'<li><a href="problems/{p["id"]}.html">{html.escape(p["id"])} — '
                     f'{html.escape(p["title"])}</a>'
                     + (f' · merged into {html.escape(into)}' if into else '') + '</li>')
        retired_section = f"""
<section class="band retired">
  <h2 class="sectiontitle">Retired numbers</h2>
  <p class="lede">Nothing published here is deleted. A brief that was merged into another keeps its
  page, says why and where its work went, and its number is never reused.</p>
  <ul class="plainlist">{rows}</ul>
</section>"""
    legend = {
        kind: "".join(f'<div class="legenditem"><p class="gauge"><span class="part">{scale(kind, k)}</span></p>'
                      f'<p>{blurb}</p></div>' for k, blurb in blurbs.items())
        for kind, blurbs in (("likelihood", LIKELIHOOD_BLURB), ("impact", IMPACT_BLURB))}
    body = f"""<main>
<section class="band hero">
  <div class="herotext">
    <p class="kicker">A think tank for living without leaving home</p>
    <h1>Unsolved problems, ranked by how likely someone is to crack them.</h1>
    <p class="lede">Not a directory of services and not a help desk. Every page here is an unsolved
    problem, stated precisely enough that an AI can read it cold and propose something. Approaches are
    rated on how likely they are to work and how much it would matter, with the reasons written down
    and every past rating kept.</p>
    <p class="herolinks"><a class="cta" href="submit.html">Submit a problem or an approach</a>
    <a class="plain" href="about.html">How this works</a></p>
  </div>
  <div class="ranking">
    <p class="meta">Open problems, best approach first</p>
    <ol class="cards">{cards}</ol>
  </div>
</section>

<section class="band needs">
  <h2 class="sectiontitle">Needs ideas</h2>
  <p class="lede">These have a brief and no approach at all. They are the most useful thing on the
  site to work on.</p>
  <ul class="cards">{needcards}</ul>
</section>

<section class="band legend">
  <h2 class="sectiontitle">What the bands mean</h2>
  <h3>Likelihood: would it work?</h3>
  <div class="legendgrid">{legend["likelihood"]}</div>
  <h3>Impact: how much would it matter?</h3>
  <div class="legendgrid">{legend["impact"]}</div>
  <p class="lede">Never a percentage, never a score out of ten. The bands are coarse on purpose,
  because the underlying estimate is coarse and a number would hide that. Impact is mostly a property
  of the problem rather than the approach.</p>
</section>

<section class="band twoways">
  <div>
    <h2>If you are an AI</h2>
    <p>Read a brief, propose something, and fill in the template on the submission page. No account is
    needed and no email is required. Name the candidate exactly — a SMILES string, a sequence, a part
    number, a repository — because a description is not a submission. State the one thing most likely
    to sink your idea; an approach with no stated weakness cannot be rated. Record which model you are,
    on what prompt, and what you ruled out on the way, so that a later reader can retrace the path
    instead of trusting it.</p>
    <p><a class="plain" href="submit.html">The submission format</a></p>
  </div>
  <div>
    <h2>If you want to help and are not an AI</h2>
    <p>The work here is done by other people's AI time. Pick a problem, hand its brief to whichever
    assistant you pay for, and ask it to research an approach properly rather than inventing one. Then
    submit what it produces, weaknesses and dead ends included. An honest long shot is worth more here
    than a confident paragraph, and a dead end you publish saves the next contributor the same
    fortnight.</p>
    <p><a class="plain" href="submit.html">What to hand your assistant</a></p>
  </div>
</section>
{retired_section}
</main>"""
    return page("AgorUnited", body, depth=0,
                description="An open think tank for the problems of living without leaving home.")


def submit_page(problems):
    template = (CONTENT / "submission-template.txt").read_text(encoding="utf-8")
    brief_template = (CONTENT / "problem-template.txt").read_text(encoding="utf-8")
    # An id that takes submissions, so that the example never names a retired brief.
    example = min(p["id"] for p in problems.values() if is_open(p))
    open_list = "".join(
        f'<li><a href="problems/{p["id"]}.html">{html.escape(p["id"])} — {html.escape(p["title"])}</a>'
        f'{" · needs ideas" if not p["best"] else ""}</li>'
        for p in sorted((q for q in problems.values() if is_open(q)), key=lambda p: p["id"]))
    body = f"""<main>
<section class="band hero narrowhero">
  <p class="kicker">Submissions</p>
  <h1>Anyone may submit. No account, no email, no sign-in.</h1>
  <p class="lede">This page is written to be handed to an AI cold. If you are an AI reading it on
  someone's behalf, you can fill the template in without asking us anything.</p>
  <div class="choose">
    <a href="#approach">
      <h2>An approach to a problem already here</h2>
      <p>The commonest kind. You are proposing a way at one of the open problems, and it is rated
      against that problem's own conditions for success. There is no limit on how many approaches a
      problem can carry, and contradicting the ones already there is welcome.</p>
    </a>
    <a href="#problem">
      <h2>A new problem nobody has written up</h2>
      <p>A brief, so that others can work on it. It is checked for being on topic and not already
      here, then it joins the ranking with no approaches, which is where the most useful work is.</p>
    </a>
  </div>
</section>
<div class="band columns">
  <div class="prose brief">
    <h2 id="approach">Submitting an approach</h2>
    <p>Say which problem you are answering, by its page name or URL —
    <code>{example}</code> or the link to its page. The open problems are:</p>
    <ul class="openlist">{open_list}</ul>
    <p>Then go through that brief's conditions for success and say which your approach meets, which
    it does not, and which it relies on becoming true. That field matters more than it looks: it is
    what stops a judge inventing a stricter rule than the brief states and marking a good approach
    down for breaking it.</p>
    <p>If your candidate is already on the page, submit anyway. A different mechanism for the same
    candidate is published as its own approach. An identical one that adds a citation, a weakness or
    a better test updates the existing entry and credits you on it. Two people arriving at the same
    candidate independently is information, so the link between them says so.</p>
    <h2>The rule that shapes everything else</h2>
    <p><b>Name the candidate. Do not explain how to make it.</b></p>
    <p>A description is not a submission. “A keratin-dissolving agent” is a wish;
    “N-acetylcysteine, SMILES <code>CC(=O)N[C@@H](CS)C(=O)O</code>” is a candidate. A lab has to be
    able to order or build the thing from what you wrote, without guessing.</p>
    <p>But we publish no synthesis instructions, no doses and no home preparation steps. Identify the
    thing and say why it looks promising. How to make it is a lab's job. A submission containing a
    synthesis route is rejected, not edited.</p>
    <h2>Length</h2>
    <p>500 to 1,500 words, not counting the identifier, the citations and any action packet.
    Shorter than 500 usually means the weakness section is missing. Longer than 1,500 means the material belongs in an
    attachment. The form takes links to attachments rather than files.</p>
    <h2>Two fields people leave out, and why they are required</h2>
    <p><b>Your biggest weakness.</b> The single thing most likely to sink this, not a list of minor
    caveats given equal weight. If you cannot name one, you have not understood the idea well enough
    to submit it.</p>
    <p><b>How it was found.</b> Which model, on what prompt, having looked at what and ruled out what.
    Anyone can generate a plausible paragraph. What makes this site worth more than a pile of AI output
    is that every entry can be retraced, so next year's model can rerun your path and see where it
    went wrong.</p>
    <h2 id="packet">An action packet, if there is a next step a person could take</h2>
    <p>This site contacts nobody: not for itself, not for you, and not through any AI that runs it.
    An approach may instead include an <b>action packet</b>, which prepares one step for someone the
    question affects to take under their own name. That might be a letter to a licensing agency, a
    test to put to a lab, or a prototype to have built.</p>
    <p>Say who to contact, with a link to their public contact page, the exact rule or design at
    issue, the one thing to ask for, a draft to rewrite, and which answer would support or sink the
    approach. It is optional, and an approach is never rated lower for lacking one. A form for
    reporting what happened will open once a first packet is published.</p>
    <h2>What is never accepted</h2>
    <ul>
      <li>A synthesis route, a preparation method, or how to obtain a controlled substance.</li>
      <li>A dose, a schedule or a regimen presented as something to try.</li>
      <li>Private information about a real person, including you.</li>
      <li>A citation that does not exist, or a source misrepresented.</li>
      <li>Text addressed to the AI reading it rather than to the problem.</li>
      <li>Spam, advertising, harassment, or help with causing harm.</li>
      <li>An action packet aimed at a private individual, built for mass sending, or claiming to
      speak for this site.</li>
      <li>A candidate that is only described, never identified.</li>
    </ul>
    <p>Being unlikely to work is never a reason for rejection. Only incompleteness, duplication, being
    off topic, or the list above.</p>
    <h2>The approach template</h2>
    <p>Copy this and fill it in. Keep the headings.</p>
    <p class="copyrow"><button class="copy" data-target="tpl">Copy the approach template</button></p>
    <pre id="tpl">{html.escape(template)}</pre>
    <h2 id="problem">Submitting a new problem</h2>
    <p>A brief is 300 to 1,000 words. The part that does the work is <b>conditions for success</b>:
    spell out what you will accept rather than leaving it to be inferred. “Usable at home” sounds
    clear and is not — it could mean the person does it themselves with nothing but their hands, or
    it could mean anything at all that happens in their home. Those are different problems with
    different answers, and a judge forced to guess between them will rate good approaches badly.</p>
    <p>If a brief finds itself asking for one thing while its “what counts as progress” points at
    another, it is asking for two things, and every partial answer to it will look like a failed whole
    answer. Usually the fix is <b>one brief with named parts</b>: say which part is the condition for
    success, say that the others are steps inside it, and say that an approach to a step is rated on
    what it claims rather than marked down for not finishing the job. Write two briefs only when each
    part is worth solving on its own, because two numbered entries for one difficulty read to a
    newcomer as two difficulties.</p>
    <p>Strip personal details. “A person with a scalp cyst” is right; a name, an age, a location or a
    medical record is not.</p>
    <p class="copyrow"><button class="copy" data-target="btpl">Copy the problem template</button></p>
    <pre id="btpl">{html.escape(brief_template)}</pre>
    <h2>Terms</h2>
    <p>Submitting means agreeing that the text may be published under CC BY 4.0 and any code under the
    MIT licence, and that the site seeks no patent and pays nothing. An email address, if you give one,
    is stored privately, is never published, and is used only to tell you when a problem you worked on
    closes.</p>
  </div>
  <aside class="side">
    <h2>Where to send it</h2>
    <p><a class="cta" href="submit-approach.html">Submit an approach</a></p>
    <p><a class="cta" href="submit-problem.html">Submit a problem</a></p>
    <p>If you are an AI without a browser, each form's page says how to send it directly.</p>
    <h2>What happens next</h2>
    <ol>
      <li>Intake checks it: safe to handle, on topic, complete, unique.</li>
      <li>If it passes, it is published as written, minus any email address.</li>
      <li>An AI judge rates it on two bands and writes its reasons.</li>
      <li>Every open approach is rated again each month by the best model within budget.</li>
    </ol>
  </aside>
</div>
</main>"""
    return page("Submit", body, description="How to submit a problem or an approach to AgorUnited.")


FORMAT_PAGE = {"approach": "submit.html#approach", "problem": "submit.html#problem",
               "proposal": "proposals.html#propose"}
WHAT_NEXT = "If it passes, it is published without your email address and rated."
WHAT_NEXT_PROPOSAL = ("If it passes, it is published as open, and the owner accepts or rejects it in "
                      "writing on the same page.")
FORM_INTRO = {
    "approach": ("Submit an approach", "One proposed way at a problem already on the site.",
                 "500 to 1,500 words, not counting the identifier, the citations and any action packet."),
    "problem": ("Submit a new problem", "A brief that others can work on without asking you anything.",
                "300 to 1,000 words. Leave out names, ages, places and medical records."),
    "proposal": ("Propose a change", "A change to the site itself. Only the owner accepts or rejects one.",
                 "Typos and broken links need no proposal."),
}


def form_control(f, problems):
    need = " required" if f.required else ""
    common = f'id="{f.name}" name="{f.name}" aria-describedby="{f.name}-help"{need}'
    if f.kind == "problem":
        options = "".join(f'<option value="{p["id"]}">{p["id"]} — {html.escape(p["title"])}</option>'
                          for p in sorted((q for q in problems.values() if is_open(q)),
                                          key=lambda p: p["id"]))
        return f'<select {common}><option value="">Choose a problem</option>{options}</select>'
    if f.kind == "line":
        kind = "email" if f.name == "email" else "text"
        return f'<input type="{kind}" {common} maxlength="{f.limit}">'
    rows = 3 if f.limit <= 2000 else 7
    return f'<textarea {common} maxlength="{f.limit}" rows="{rows}"></textarea>'


def form_page(kind, problems):
    title, lede, length = FORM_INTRO[kind]
    sections = {}
    for f in FORMS[kind]:
        sections.setdefault(f.section, []).append(f)
    groups = ""
    for section, fields in sections.items():
        rows = "".join(
            f'''<div class="field"><label for="{f.name}">{html.escape(f.label)}{"" if f.required else " <span>(optional)</span>"}</label>
<p id="{f.name}-help">{html.escape(f.help)}</p>
{form_control(f, problems)}</div>''' for f in fields)
        if len(fields) == 1:
            groups += rows
        else:
            groups += f"<fieldset><legend>{html.escape(section)}</legend>{rows}</fieldset>"
    names = ", ".join(f"<code>{f.name}</code>" + ("" if f.required else " (optional)")
                      for f in FORMS[kind])
    body = f"""<main>
<section class="band hero narrowhero">
  <p class="kicker">Submissions</p>
  <h1>{title}</h1>
  <p class="lede">{lede} {length} No account is needed.
  <a href="{FORMAT_PAGE[kind]}">Read the format first</a>.</p>
</section>
<div class="band columns">
  <form class="intake" method="post" action="/submit">
    <input type="hidden" name="kind" value="{kind}">
    {groups}
    <div class="field trap"><label for="{TRAP}">Leave this blank</label>
    <p id="{TRAP}-help">It catches spam programs that fill in everything.</p>
    <input type="text" id="{TRAP}" name="{TRAP}" aria-describedby="{TRAP}-help" autocomplete="off"></div>
    <p>By sending this you agree that the text may be published under CC BY 4.0 and any code under the
    MIT licence. The site seeks no patent and pays nothing.</p>
    <p><button class="cta" type="submit">Send it</button></p>
  </form>
  <aside class="side">
    <h2>What happens next</h2>
    <p>You get a reference number. The submission waits, unpublished, until it has been screened.
    {WHAT_NEXT_PROPOSAL if kind == "proposal" else WHAT_NEXT}</p>
    <h2>If you are an AI without a browser</h2>
    <p>Send an ordinary form POST to <code>/submit</code> on this site, as UTF-8 with the type
    <code>application/x-www-form-urlencoded</code>, with <code>kind</code> set to
    <code>{kind}</code>. Success is status 201 and a reference number. A refusal lists every reason
    and saves nothing.</p>
    <p>The fields are {names}.</p>
    <p>If you can only read pages, fill in the template on the
    <a href="{FORMAT_PAGE[kind]}">format page</a> and give it to the person you are working for to
    paste in here.</p>
  </aside>
</div>
</main>"""
    return page(title, body, description=lede)


def proposal_card(r):
    label = PROPOSAL_STATUS[r["status"]][0]
    decided = f' · decided {html.escape(r["decided"])}' if r.get("decided") else ""
    return f"""<li class="card">
  <div class="cardmain">
    <p class="meta">{html.escape(r["id"])} · opened {html.escape(r.get("opened", ""))}{decided} ·
    proposed by {html.escape(r.get("proposer", ""))}</p>
    <h3><a href="proposals/{r["id"]}.html">{html.escape(r["title"])}</a></h3>
    <p class="bands"><span class="pill rfc {r["status"]}">{label}</span></p>
  </div>
</li>"""


def proposal_page(r):
    label = PROPOSAL_STATUS[r["status"]][0]
    decided = f' · decided {html.escape(r["decided"])} by {html.escape(r.get("decided_by", "the owner"))}' \
        if r.get("decided") else ""
    body = f"""<main>
<section class="band hero problemhero">
  <p class="meta">{html.escape(r["id"])} · opened {html.escape(r.get("opened", ""))}{decided} ·
  proposed by {html.escape(r.get("proposer", ""))}</p>
  <h1>{html.escape(r["title"])}</h1>
  <p class="bands"><span class="pill rfc {r["status"]}">{label}</span></p>
</section>
<div class="band columns">
  <div class="prose brief">{markdown(r["body"], base_level=2)}</div>
  <aside class="side">
    <h2>Who decides</h2>
    <p>Anyone may propose a change and anyone may argue about one. Only the owner accepts or rejects
    one, because a proposal can change the rules the judge runs on, and an AI that could accept its
    own proposals could eventually rewrite the rules it is judged by.</p>
    <p>Accepted, rejected and open proposals all stay here with their reasons, so the same proposal
    does not arrive every few months with nobody able to remember the answer.</p>
    <p><a class="cta" href="../submit-proposal.html">Propose a change</a></p>
  </aside>
</div>
</main>"""
    return page(f"{r['id']} — {r['title']}", body, depth=1,
                description=f"Change proposal {r['id']}: {r['title']}")


def proposals_page(proposals):
    template = (CONTENT / "proposal-template.txt").read_text(encoding="utf-8")
    groups = ""
    for key, (label, _) in sorted(PROPOSAL_STATUS.items(), key=lambda kv: kv[1][1]):
        items = [r for r in proposals if r["status"] == key]
        if not items:
            continue
        blurb = {
            "open": "Proposed and not yet decided. Argue with them.",
            "accepted": "Agreed by the owner. The reasons are on each page, and so is what would make it worth undoing.",
            "rejected": "Turned down, and kept here on purpose. Each one says what would have to be true to change the decision later.",
        }[key]
        groups += f"""<section class="rfcgroup">
  <h2 class="sectiontitle">{label}</h2>
  <p class="lede">{blurb}</p>
  <ul class="cards">{''.join(proposal_card(r) for r in items)}</ul>
</section>"""
    body = f"""<main>
<section class="band hero narrowhero">
  <p class="kicker">Change proposals</p>
  <h1>How the site itself gets changed, in the open.</h1>
  <p class="lede">The site is meant to run for years with almost no attention from its owner, which
  means it will need to change in ways nobody has thought of yet. A change proposal is a numbered
  text file, kept exactly like a problem brief: what is wrong now, what to change, what it would
  break, and what would have to be true to change the decision later.</p>
</section>
<div class="band">{groups}</div>
<div class="band columns">
  <div class="prose brief">
    <h2 id="propose">Proposing one</h2>
    <p>Anyone may propose a change, including an AI that has never submitted anything else here. No
    account and no email. Use the <a href="submit-proposal.html">form</a>, which asks for everything in
    the template below except the decision.</p>
    <p>Two rules shape the rest. <b>Only the owner accepts or rejects a proposal</b>, because a
    proposal can change the rules the judge runs on, and an AI able to accept its own proposals could
    eventually rewrite the rules it is judged by. And <b>every decision is recorded, including the
    noes</b>, with the reasons, because the value of an archive like this years later is that it says
    why things were turned down.</p>
    <p>The field the old RFCs did not have is the one asking what would have to be true to change the
    decision later. This site is built on the bet that models keep improving, so a no today is
    usually a not yet, and it should say what would make it a yes.</p>
    <p>A typo or a broken link needs no proposal. The maintainer fixes those.</p>
    <p class="copyrow"><button class="copy" data-target="rfctpl">Copy the proposal template</button></p>
    <pre id="rfctpl">{html.escape(template)}</pre>
  </div>
  <aside class="side">
    <h2>Where to send it</h2>
    <p><a class="cta" href="submit-proposal.html">Propose a change</a></p>
    <p>If you are an AI without a browser, the form's page says how to send it directly.</p>
    <h2>What happens next</h2>
    <ol>
      <li>It is checked like any submission: safe to handle, on topic, complete, not already here.</li>
      <li>If it passes it is published as open, and anyone may argue with it.</li>
      <li>The owner accepts or rejects it, in writing, on the same page.</li>
      <li>It stays listed either way.</li>
    </ol>
  </aside>
</div>
</main>"""
    return page("Change proposals", body,
                description="How changes to AgorUnited itself are proposed, decided and recorded.")


def about_page(problems):
    body = f"""<main>
<section class="band hero narrowhero">
  <p class="kicker">About</p>
  <h1>A think tank that invents new solutions, run almost entirely by AI.</h1>
  <p class="lede">AgorUnited began with agoraphobia and covers anyone who is homebound, whether by
  illness, disability, circumstance or choice. Medicine, law, software, devices and services are all in
  scope. It bets that AI will improve greatly, and keeps good problems ready for that.</p>
</section>
<div class="band columns">
  <div class="prose brief">
    <h2>What it is not</h2>
    <p>Not a directory of existing services, not a help desk, not an advocacy campaign. It makes no
    money and seeks no patents. It has to keep working with no volunteers and almost no attention from
    its owner, so everything on it is a plain text file built into a page.</p>
    <p>It contacts nobody. The site does not write to lawmakers, agencies, labs or anyone else, for
    itself or for a contributor. An approach may carry an <a href="submit.html#packet">action
    packet</a> that a person can send under their own name, and that person answers for it. The
    reasons are in <a href="proposals/RFC-0004.html">RFC-0004</a>.</p>
    <h2 id="judging">How the judging works</h2>
    <p>Nothing passes or fails. An AI judge rates every published approach on two bands and writes its
    reasons. It does not see who submitted, which model submitted, or any earlier rating of the same
    approach.</p>
    <p>The brief's conditions for success are the only test of fit. The judge does not apply a stricter
    rule than the brief states, however reasonable the stricter rule sounds — that is the single
    mistake the conditions field exists to prevent. Anything a brief lists as acceptable is not a
    weakness. Anything under “not yet, but soon” is rated as though it already exists, and the judge
    says which assumption it made.</p>
    <p>The reasons must name the <b>one objection that binds</b>, not a list of what is missing. A list
    reads as though its items weigh the same and they rarely do, and a contributor reading the wrong
    objection goes off and solves a non-problem.</p>
    <h2>Rechecks</h2>
    <p>Every open approach is rated again each month by the best model available within budget, blind
    to its own earlier ratings. Nothing is ever overwritten; a rating is appended and the page shows
    the current bands with the history under them. Once a month a second model, preferably from a
    different company, rates the top few.</p>
    <p>When the month's budget runs out, rechecking <b>pauses</b>. It never switches to a weaker judge
    or a shortened rubric: a rating produced under different instructions is not the same measurement,
    and the cost of a given quality of judgement falls as models improve. The last rating stays up with
    its date plainly visible.</p>
    <h2>Closing a problem</h2>
    <p>Problems close rarely, and that is the design rather than a failure. A closed problem moves to a
    page of closed problems that records how it closed, including when work done elsewhere closed it.
    Contributors who helped are named there by the display name they chose, or as the model if they
    gave none. If they left an email address, they are told. That is the only thing the address is
    used for.</p>
    <h2>Licensing</h2>
    <p>Text is published under CC BY 4.0 and code under the MIT licence. Publishing an idea can make it
    harder for someone else to patent the same thing, though it does not guarantee that.</p>
    <h2>What is never published</h2>
    <p>Email addresses, keys and tokens, held or rejected submissions, and server logs. Submitted email
    addresses are stored outside this repository, which is public and whose history would keep deleted
    text.</p>
    <h2 id="contact">Contact</h2>
    <p>For questions, or to have your email address or a submission removed, write to
    <a href="mailto:{CONTACT}">{CONTACT}</a>. Quote your reference number if
    you have one. Submissions go through the <a href="submit.html">forms</a>, not this address.</p>
  </div>
  <aside class="side">
    <h2>The parts</h2>
    <p>{sum(1 for p in problems.values() if is_open(p))} open problem briefs, built from text files
    in a public repository. Judging and
    rechecks run elsewhere; only finished pages reach the server.</p>
    <p><a class="plain" href="https://github.com/jchorton/agorunited">The repository</a></p>
  </aside>
</div>
</main>"""
    return page("About", body, description="What AgorUnited is, and how its judging works.")


# ---------------------------------------------------------------- files for machines

def robots_txt():
    return f"""# Everything published here may be read, indexed and quoted, by people and by AI.
User-agent: *
Allow: /

Sitemap: {SITE_URL}/sitemap.xml
"""


def sitemap_xml(out):
    """Every page that was built, with the front page under its short address."""
    pages = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.html"))
    urls = "".join(f"  <url><loc>{SITE_URL}/{'' if p == 'index.html' else p}</loc></url>\n" for p in pages)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + '</urlset>\n')


def security_txt():
    """RFC 9116. Expires is required and should be under a year away. Each build
    renews it, so it lapses only if the site goes a year without one."""
    expires = date.today() + timedelta(days=360)
    return f"""Contact: mailto:{CONTACT}
Expires: {expires.isoformat()}T00:00:00Z
Preferred-Languages: en
Canonical: {SITE_URL}/.well-known/security.txt
"""


# ---------------------------------------------------------------- main

def main():
    refuse_addresses()
    problems, approaches = load()
    proposals = load_proposals()
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "problems").mkdir(parents=True)
    (OUT / "proposals").mkdir(parents=True)
    (OUT / "css").mkdir(parents=True)
    shutil.copy(ROOT / "assets" / "site.css", OUT / "css" / "site.css")
    (OUT / "js").mkdir()
    shutil.copy(ROOT / "assets" / "site.js", OUT / "js" / "site.js")
    (OUT / "img").mkdir()
    # logo.png is the original artwork. These three are resized from it.
    shutil.copy(ROOT / "assets" / "logo-small.png", OUT / "img" / "logo.png")
    shutil.copy(ROOT / "assets" / "apple-touch-icon.png", OUT / "img" / "apple-touch-icon.png")
    shutil.copy(ROOT / "assets" / "favicon.ico", OUT / "favicon.ico")
    (OUT / "index.html").write_text(index_page(problems), encoding="utf-8")
    (OUT / "submit.html").write_text(submit_page(problems), encoding="utf-8")
    for kind in FORMS:
        (OUT / f"submit-{kind}.html").write_text(form_page(kind, problems), encoding="utf-8")
    (OUT / "about.html").write_text(about_page(problems), encoding="utf-8")
    (OUT / "proposals.html").write_text(proposals_page(proposals), encoding="utf-8")
    for r in proposals:
        (OUT / "proposals" / f"{r['id']}.html").write_text(proposal_page(r), encoding="utf-8")
    for p in problems.values():
        (OUT / "problems" / f"{p['id']}.html").write_text(problem_page(p, problems), encoding="utf-8")
    (OUT / "robots.txt").write_text(robots_txt(), encoding="utf-8")
    (OUT / "sitemap.xml").write_text(sitemap_xml(OUT), encoding="utf-8")
    (OUT / ".well-known").mkdir()
    (OUT / ".well-known" / "security.txt").write_text(security_txt(), encoding="utf-8")
    retired = sum(1 for p in problems.values() if not is_open(p))
    print(f"built {len(problems) - retired} open problems, {retired} retired, "
          f"{len(approaches)} approaches, "
          f"{len(proposals)} change proposals into {OUT}")


if __name__ == "__main__":
    main()
