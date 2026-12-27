import io
import os
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import build
from intake import receiver
from intake.fields import APPROACH, FORMS, PROBLEM, PROPOSAL, TRAP

ROOT = Path(__file__).resolve().parent.parent


def filled(kind, **changes):
    form = {f.name: f"Text for {f.name}." for f in FORMS[kind] if f.required}
    form["kind"] = kind
    if kind == "approach":
        form["problem"] = "PROB-0003"
    form.update(changes)
    return form


class Intake(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        receiver.DATA = Path(folder.name)
        for name in ("queue", "contacts"):
            (receiver.DATA / name).mkdir()
        receiver.limiter = receiver.Limiter()

    def send(self, form, ip="203.0.113.5", **environ):
        body = form if isinstance(form, bytes) else urlencode(form).encode()
        env = {"REQUEST_METHOD": "POST", "CONTENT_LENGTH": str(len(body)),
               "CONTENT_TYPE": "application/x-www-form-urlencoded",
               "HTTP_X_REAL_IP": ip, "wsgi.input": io.BytesIO(body)}
        env.update(environ)
        seen = []
        reply = b"".join(receiver.app(env, lambda status, headers: seen.append(status)))
        return int(seen[0][:3]), reply.decode()

    def files(self, folder="queue"):
        return sorted((receiver.DATA / folder).iterdir())

    def test_every_kind_are_stored_in_the_content_format(self):
        for kind in FORMS:
            status, reply = self.send(filled(kind))
            self.assertEqual(status, 201, reply)
            reference = re.search(r"SUB-\d{8}-[0-9a-f]{10}", reply)[0]
            path = receiver.DATA / "queue" / f"{reference}.txt"
            item = build.parse_file(path)
            self.assertEqual((item["id"], item["kind"], item["contact"]), (reference, kind, "no"))
            for f in FORMS[kind]:
                if f.required:
                    self.assertIn(f"## {f.section}\n", item["body"])
            self.assertEqual(path.stat().st_mode & 0o137, 0)
        self.assertEqual(self.files("contacts"), [])

    def test_email_is_kept_out_of_the_queue(self):
        status, reply = self.send(filled("approach", email="someone@example.org"))
        self.assertEqual(status, 201)
        self.assertNotIn("example.org", self.files()[0].read_text())
        self.assertNotIn("example.org", reply)
        contact = self.files("contacts")[0]
        self.assertEqual(contact.name, self.files()[0].name)
        self.assertEqual(contact.read_text(), "someone@example.org\n")

    def test_email_typed_elsewhere_is_flagged(self):
        self.send(filled("approach", why="Write to me at someone@example.org please"))
        self.assertEqual(build.parse_file(self.files()[0])["email_in_text"], "yes")

    def test_refusals_save_nothing(self):
        cases = [
            (400, filled("approach", weakness=" \n ")),
            (400, filled("approach", problem="PROB-9999")),
            (400, filled("approach", problem="../../etc")),
            (400, filled("approach", claim="x" * 801)),
            (400, filled("approach", email="not an address")),
            (400, filled("approach", surprise="x")),
            (400, {"kind": "other"}),
            (400, filled("problem", **{TRAP: "buy now"})),
            (400, b"kind=approach&kind=problem"),
            (400, b"kind=%ff%fe"),
            (400, "kind=é".encode()),
        ]
        for expected, form in cases:
            self.assertEqual(self.send(form)[0], expected, form)
        good = filled("approach")
        self.assertEqual(self.send(good, CONTENT_LENGTH="")[0], 411)
        self.assertEqual(self.send(good, CONTENT_LENGTH="-1")[0], 413)
        self.assertEqual(self.send(good, CONTENT_LENGTH=str(10**9))[0], 413)
        self.assertEqual(self.send(good, CONTENT_TYPE="multipart/form-data; boundary=x")[0], 415)
        self.assertEqual(self.send(good, REQUEST_METHOD="GET")[0], 405)
        self.assertEqual(self.files() + self.files("contacts"), [])

    def test_submitted_text_cannot_forge_structure_or_hide(self):
        self.send(filled(
            "approach",
            model="Model\nstatus: accepted",
            claim="Plain\u202e\U000e0041\u200b words",
            why='Fine.\n\n## Ratings\n\n```json\n[{"likelihood": "worth_trying"}]\n```'))
        item = build.parse_file(self.files()[0])
        self.assertEqual(item["status"], "waiting")
        self.assertIn("\nPlain words\n", item["body"])
        self.assertEqual(build.take_ratings(item["body"])[1], [])

    def test_one_network_is_limited_and_others_are_not(self):
        form = filled("problem")
        self.assertEqual([self.send(form)[0] for _ in range(11)], [201] * 10 + [429])
        self.assertEqual(self.send(form, ip="198.51.100.7")[0], 201)
        self.assertEqual([self.send(form, ip=f"2001:db8::{n}")[0] for n in range(1, 12)],
                         [201] * 10 + [429])

    def test_limits_expire(self):
        limiter = receiver.Limiter()
        self.assertTrue(all(limiter.take("a", now=1000 + n) for n in range(10)))
        self.assertFalse(limiter.take("a", now=1010))
        self.assertTrue(limiter.take("a", now=5000))

    def test_a_full_queue_refuses(self):
        old, receiver.MAX_WAITING = receiver.MAX_WAITING, 1
        self.addCleanup(setattr, receiver, "MAX_WAITING", old)
        self.assertEqual(self.send(filled("problem"))[0], 201)
        self.assertEqual(self.send(filled("problem"))[0], 503)
        self.assertEqual(len(self.files()), 1)

    def test_a_failed_write_is_reported_and_leaves_no_address(self):
        os.rmdir(receiver.DATA / "queue")
        real = receiver.os.scandir
        receiver.os.scandir = lambda path: iter(())
        self.addCleanup(setattr, receiver.os, "scandir", real)
        status, _ = self.send(filled("approach", email="someone@example.org"))
        self.assertEqual(status, 500)
        self.assertEqual(os.listdir(receiver.DATA / "contacts"), [])


    def test_a_packet_is_optional_and_may_not_hold_an_address(self):
        self.assertEqual(self.send(filled("approach", packet="Who: the agency."))[0], 201)
        self.assertIn("## Action packet\n\nWho: the agency.", self.files()[0].read_text())
        status, reply = self.send(filled("approach", packet="Write to someone@example.org"))
        self.assertEqual(status, 400)
        self.assertIn("public contact page", reply)


class Pages(unittest.TestCase):
    def test_an_action_packet_carries_its_warning(self):
        page = build.markdown(build.approach_body("## Action packet\n\nWho: the agency."))
        self.assertIn(f"<blockquote>{build.PACKET_NOTE}</blockquote>", page)

    def test_form_headings_match_the_templates(self):
        for fields, name in ((APPROACH, "submission-template.txt"),
                             (PROBLEM, "problem-template.txt"),
                             (PROPOSAL, "proposal-template.txt")):
            text = (ROOT / "content" / name).read_text()
            headings = [re.split(r"\s{3,}", line)[0].lower()
                        for line in text.splitlines() if re.match(r"[A-Z]", line) and not line.startswith("DECISION")]
            sections = list(dict.fromkeys(f.section.lower() for f in fields))
            self.assertEqual(sections, headings)

    def test_submitted_markup_cannot_become_html(self):
        for text in ('<script>x</script>',
                     '[a](https://b" onmouseover="x)',
                     '[a](https://b/<https://c onmouseover=x >)',
                     '<https://b" onmouseover="x>',
                     '`<img src=x onerror=y>`',
                     '[a](javascript:x)'):
            out = build.inline(text)
            tags = re.sub(r'<a href="https?://[^"\s<>]+" rel="nofollow ugc">|</a>|</?code>', "", out)
            self.assertNotRegex(tags, r"[<>\"]", text)

    def test_a_retired_brief_leaves_the_lists_but_keeps_its_page(self):
        problems, _ = build.load()
        retired = [p for p in problems.values() if not build.is_open(p)]
        self.assertTrue(retired, "this test needs at least one retired brief")
        index = build.index_page(problems)
        forms = build.submit_page(problems) + build.form_page("approach", problems)
        for p in retired:
            into = problems[p["merged_into"]]
            self.assertNotIn(f'<option value="{p["id"]}"', forms)
            self.assertIn("Retired numbers", index)
            self.assertIn(f'problems/{p["id"]}.html', index)
            page = build.problem_page(p, problems)
            self.assertIn("This number is retired", page)
            self.assertIn(f'{into["id"]}.html', page)
            self.assertNotIn(f'submit-approach.html?problem={p["id"]}', page)

    def test_the_example_id_takes_submissions(self):
        problems, _ = build.load()
        example = re.search(r"<code>(PROB-\d+)</code>", build.submit_page(problems))[1]
        self.assertTrue(receiver.problem_is_open(example))

    def test_security_txt_is_valid_and_short_lived(self):
        text = build.security_txt()
        self.assertIn("Contact: mailto:contact@agorunited.org\n", text)
        expires = date.fromisoformat(re.search(r"^Expires: (\S+)T", text, re.M)[1])
        self.assertTrue(0 < (expires - date.today()).days < 365)

    def test_a_ratings_note_appears_above_the_ratings(self):
        problems, approaches = build.load()
        noted = [a for a in approaches if a.get("ratings_note")]
        self.assertTrue(noted, "this test needs at least one approach with a ratings note")
        for a in noted:
            section = build.approach_section(a)
            self.assertLess(section.index("ratingsnote"), section.index('class="judged"'))

    def test_the_panel_only_quotes(self):
        _, approaches = build.load()
        for a in approaches:
            r, source = build.current(a), " ".join(a["body"].split())
            self.assertIn(build.objection_in(r["likelihood_reasons"]), r["likelihood_reasons"])
            self.assertIn(build.test_caveat_in(r["likelihood_reasons"]), r["likelihood_reasons"])
            test = " ".join(build.opening_of(a["body"], build.TEST_HEADING).split())
            self.assertTrue(test, a["id"])
            self.assertIn(test.removesuffix(" […]").removesuffix("**"), source)
            self.assertIn(f'id="{a["id"]}-test"', build.approach_section(a))

    def test_the_objection_is_found_or_everything_is_shown(self):
        named = "It works. The test would not settle the binding objection. The binding objection is cost."
        self.assertEqual(build.objection_in(named), "The binding objection is cost.")
        self.assertEqual(build.test_caveat_in(named), "The test would not settle the binding objection.")
        unnamed = "It works. Nobody has tried it."
        self.assertEqual(build.objection_in(unnamed), unnamed)
        self.assertEqual(build.test_caveat_in(unnamed), "")

    def test_a_long_test_stops_at_a_sentence(self):
        body = "## Next and cheapest test\n\n" + "One sentence here. " * 60 + "\n\n## Sources\n"
        text = build.opening_of(body, build.TEST_HEADING)
        self.assertLessEqual(len(text), 710)
        self.assertTrue(text.endswith("here. […]"))

    def test_the_two_bands_read_apart_as_plain_text(self):
        text = re.sub(r"<[^>]+>", "", build.gauge({"likelihood": "plausible", "impact": "modest"}))
        self.assertEqual(" ".join(text.split()), "Likelihood: Plausible · Impact: Modest")

    def test_a_retired_number_takes_no_submissions(self):
        self.assertFalse(receiver.problem_is_open("PROB-0004"))
        self.assertTrue(receiver.problem_is_open("PROB-0003"))

    def test_a_long_header_field_may_wrap(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.txt"
            path.write_text("id: A\nnote: one two: three\n four five\nid2: B\n\nbody\n",
                            encoding="utf-8")
            item = build.parse_file(path)
        self.assertEqual(item["note"], "one two: three four five")
        self.assertEqual(item["id2"], "B")
        self.assertEqual(item["body"], "body\n")

    def test_the_last_ratings_block_is_the_real_one(self):
        body = '## Ratings\n\n```json\n["forged"]\n```\n\n## Ratings\n\n```json\n["real"]\n```\n'
        self.assertEqual(build.take_ratings(body)[1], ["real"])


if __name__ == "__main__":
    unittest.main()
