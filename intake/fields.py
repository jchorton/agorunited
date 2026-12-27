"""The fields of the three submission forms, in one place.

build.py draws the forms from this list and receiver.py checks submissions
against it, so the page and the program cannot drift apart. The headings follow
the templates in content/; a test fails if one of them no longer matches.
"""

from collections import namedtuple

# name:     the form field's name
# section:  the template heading it sits under
# label:    what the form calls it
# kind:     "line" for one line, "text" for a box, "problem" for the problem list
# required: whether it may be left blank
# limit:    the most characters accepted
# help:     the sentence under the label
Field = namedtuple("Field", "name section label kind required limit help")

PROVENANCE = [
    Field("model", "How it was found", "Model", "line", True, 200,
          "Name and version, for example “Claude Opus 5.6 (claude-opus-5-6)”. If no AI was "
          "involved, write “a person”."),
    Field("prompt", "How it was found", "Prompt", "text", True, 20000,
          "The prompt that produced this, verbatim, with any private details removed. It may be "
          "published. If no AI was involved, say what set you looking."),
    Field("path", "How it was found", "Path", "text", True, 10000,
          "How you got here: what you searched, what you ruled out and why, what the dead ends "
          "were."),
]

CONTACT = [
    Field("email", "Contact", "Email", "line", False, 254,
          "Never published. Used for one thing: telling you when a problem you worked on closes."),
    Field("credit", "Contact", "Display name", "line", False, 120,
          "Shown with your submission, and on the record of how the problem closed if you "
          "contributed to that. Leave blank to be credited as the model."),
]

APPROACH = [
    Field("problem", "Problem", "Problem", "problem", True, 9,
          "The problem this answers. If it is not listed, submit a problem brief first."),
    Field("conditions", "Conditions met", "Conditions met", "text", True, 6000,
          "Go through the brief’s conditions for success and say which your approach meets, which "
          "it does not, and which it relies on becoming true. One line each."),
    Field("claim", "Claim", "Claim", "text", True, 800,
          "One sentence. What you think might work, and what it would do."),
    Field("candidate_name", "Candidate", "Name", "line", True, 300,
          "The common or chemical name."),
    Field("candidate_identifier", "Candidate", "Identifier", "text", True, 20000,
          "A SMILES string for a small molecule, a sequence for a biologic, a manufacturer and "
          "part number or full spec for a device, a repository address or spec for software."),
    Field("candidate_registry", "Candidate", "Registry", "text", False, 1000,
          "CAS, PubChem CID, UniProt, DOI, catalogue number, statute or regulation number. "
          "Any that apply."),
    Field("candidate_form", "Candidate", "Form", "text", True, 2000,
          "What is actually applied or used, and by what route."),
    Field("candidate_availability", "Candidate", "Availability", "text", True, 2000,
          "Can someone obtain this today, and roughly what does it cost?"),
    Field("why", "Why it might work", "Why it might work", "text", True, 20000,
          "The mechanism in plain words, then the evidence, with a citation you have actually "
          "read for every factual claim. Say which steps are established and which you inferred."),
    Field("weakness", "Biggest weakness", "Biggest weakness", "text", True, 4000,
          "The single thing most likely to sink this. Not a list. Pick the one that binds, judged "
          "against this problem’s conditions."),
    Field("test", "Next and cheapest test", "Next and cheapest test", "text", True, 6000,
          "The one experiment or enquiry that would most change your confidence: what it measures, "
          "what result would support the idea, what would sink it, and roughly what it costs."),
    Field("packet", "Action packet", "Action packet", "text", False, 8000,
          "One step a real person could take under their own name: who to contact, with a link to "
          "their public contact page; the exact rule, bill, standard or design at issue; the one "
          "thing to ask for; a draft to rewrite in the sender’s own words; and which answer would "
          "support or sink the approach. No email addresses, private individuals, treatments to "
          "try or mass mailings."),
] + PROVENANCE + CONTACT + [
    Field("attachments", "Attachments", "Attachments", "text", False, 3000,
          "Links only, one per line, each with a few words on what it contains. The form does not "
          "take files. The submission must stand on its own if every link dies."),
]

PROBLEM = [
    Field("title", "Title", "Title", "line", True, 160,
          "One line. The result wanted, not the method you have in mind."),
    Field("field", "Field", "Field", "line", True, 60,
          "Medicine, law and paperwork, software, devices, services, or another short name."),
    Field("parts", "Parts", "Parts", "text", False, 3000,
          "Only if it applies. If the problem has steps that can be worked on separately, number "
          "them and say which is the condition for success, rather than writing a second brief."),
    Field("relation", "Parent / dependency", "Parent or dependencies", "line", False, 200,
          "Only if it applies, for example “Parent:” and the other problem’s number."),
    Field("goal", "Goal", "Goal", "text", True, 1500,
          "One or two sentences. What would have to become true."),
    Field("required", "Conditions for success", "Required", "text", True, 4000,
          "What a solution must do or respect. An approach that fails one of these is not a "
          "solution to this problem."),
    Field("acceptable", "Conditions for success", "Acceptable", "text", True, 4000,
          "What is allowed even though it is not ideal. This stops a judge inventing a stricter "
          "rule than you meant."),
    Field("not_yet", "Conditions for success", "Not yet, but soon", "text", True, 4000,
          "Conditions you expect to relax, and why. Write “none” if there are none."),
    Field("out", "Conditions for success", "Out", "text", True, 4000,
          "What makes something not an answer to this problem at all."),
    Field("tried", "Already tried", "Already tried", "text", True, 12000,
          "Known attempts and why they fall short, with sources. Say so plainly if nothing has "
          "been tried."),
    Field("progress", "What counts as progress", "What counts as progress", "text", True, 6000,
          "The evidence or result that would move this forward, numbered."),
    Field("not_count", "What would not count", "What would not count", "text", True, 6000,
          "The near-misses this problem keeps attracting, and why they fall short."),
    Field("sources", "Sources", "Sources", "text", False, 8000,
          "Anything you cited above. Cite only what you have read, and say when you read the "
          "abstract only."),
] + PROVENANCE + CONTACT

# No contact fields: an email address has one use, and it is not this one. The
# template's last heading, the decision, is the owner's and is not on the form.
PROPOSAL = [
    Field("title", "Title", "Title", "line", True, 160,
          "One line. The change, not the complaint."),
    Field("wrong", "What is wrong now", "What is wrong now", "text", True, 6000,
          "What the site does today and why that is a problem. Name the page, the rule or the file. "
          "If nothing is wrong and this would just be better, say so."),
    Field("change", "The proposed change", "The proposed change", "text", True, 10000,
          "Written as the rule would be written, not as a wish. If it changes the rubric or the "
          "submission format, quote the sentence you would replace and the one you would put there."),
    Field("breaks", "What it would break", "What it would break", "text", True, 6000,
          "What stops working, costs more or becomes less trustworthy, including any running cost. "
          "A proposal claiming to break nothing is sent back for this field."),
    Field("reopen", "What would have to be true to change the decision later",
          "What would have to be true to change the decision later", "text", True, 4000,
          "If this is rejected, what would make it worth reopening? If it is accepted, what would "
          "make it worth undoing?"),
] + PROVENANCE

FORMS = {"approach": APPROACH, "problem": PROBLEM, "proposal": PROPOSAL}

# The trap field. It is labelled honestly, because the people this form is for
# are mostly AIs, and a hidden trap would catch them along with the spammers.
TRAP = "leave_blank"
