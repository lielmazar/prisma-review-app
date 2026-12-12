"""The AI rater manual: one self-contained markdown document built from the queue's decision tree, its
in-scope lists and the rater text (guides/<queue>/rater.json, stored as queues/<q>/rater.json).

It says nothing about the study design, other raters or expected results: only what a rater with no prior
knowledge needs to apply the eligibility criteria. Its SHA-256 identifies the version a rating used.
"""
import hashlib
import json
import re
import unicodedata

try:
    from . import tree as dtree
except ImportError:
    import tree as dtree


def _list_md(code, lst):
    out = [f"### List {code}: {lst['title']}", "", lst["intro"], "", "| Code | Item | Examples | Source |", "|---|---|---|---|"]
    for it in lst["items"]:
        name = it["name"] + (f" (family {it['family']})" if it.get("family") else "")
        out.append(f"| {it['code']} | {name} | {it.get('examples') or ''} | {it.get('source') or ''} |")
    if lst.get("out"):
        out += ["", "Not in this list: " + "; ".join(lst["out"]) + "."]
    for b in lst.get("borderline") or []:
        out.append(f"- {b}")
    return "\n".join(out)


def lists_md(cfg):
    return {code: _list_md(code, lst) for code, lst in (cfg.get("lists") or {}).items()}


def render(cfg, rater):
    tree = cfg["tree"]
    stage_labels = cfg["fields"][cfg.get("tree_field", "primary")].get("labels", {})
    md = [f"# {rater['title']}", "", "## Purpose", "", rater["purpose"], "", "## How to rate", ""]
    md += [f"{i}. {s}" for i, s in enumerate(rater["how_to_rate"], 1)]
    md += ["", "## Decision tree", "", "### Eligibility (answer yes, no or unclear)", ""]
    steps = tree["inclusion"]
    for si, step in enumerate(steps):
        if "group" in step:
            after = steps[si + 1] if si + 1 < len(steps) else None
            nxt = (after["questions"][0]["id"] if "group" in after else after["id"]) if after else "the stage questions"
            md.append("The next three questions are asked in order until one is answered yes. If all three are no, "
                      f"the record is excluded ({step['reason']}).")
            md.append("")
            for qn in step["questions"]:
                md.append(f"- **{qn['id']}. {qn['q']}** {qn.get('help', '')} Yes: go to {nxt}.")
            md.append("")
            continue
        out = f"{step['exclude_on'].capitalize()}: exclude ({step['reason']})."
        md += [f"- **{step['id']}. {step['q']}** {step.get('help', '')} {out}", ""]
    md += ["### Primary stage (answer yes or no; only for eligible records)", ""]
    for n in tree["stage"]:
        res = []
        if n.get("yes"):
            res.append(f"Yes: {n['yes']} ({stage_labels.get(n['yes'], n['yes'])}).")
        if n.get("no"):
            res.append(f"No: {n['no']} ({stage_labels.get(n['no'], n['no'])}).")
        md.append(f"- **{n['id']}. {n['q']}** {n.get('help', '')} {' '.join(res)}")
    md += ["", rater["decision_rules"], "", "Other stages covered: any of "
           + ", ".join(f"{k} ({v})" for k, v in stage_labels.items()) + ", besides the primary one."]
    flags = cfg["fields"].get("flags", {}).get("options", [])
    if flags:
        md += ["", "Flags (optional): " + ", ".join(flags) + "."]
    md += ["", "## In-scope lists", ""]
    md += [v + "\n" for v in lists_md(cfg).values()]
    md += ["## Answer format", "", rater["answer_format"], "", "## Worked examples", "",
           "These examples are invented for this manual; they are not records you will be asked to rate.", ""]
    for i, ex in enumerate(rater["examples"], 1):
        md += [f"### Example {i}", "", f"Title: {ex['title']}", "", f"Abstract: {ex['abstract'] or '(no abstract)'}", "",
               "Answers:", "", "```json", json.dumps(ex["answers"], ensure_ascii=False, indent=1), "```", ""]
        if ex.get("note"):
            md += [ex["note"], ""]
        md += [f"Result: {ex['result']}", ""]
    text = "\n".join(md).strip() + "\n"
    return text


def version(text, tree_version="2"):
    """Manual version: tree version plus the first 12 hex digits of the manual's SHA-256."""
    return f"v{tree_version}-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def rating_schema(cfg):
    ids = [q["id"] for q in dtree.questions(cfg["tree"])]
    stages = cfg["fields"][cfg.get("tree_field", "primary")]["options"]
    flags = cfg["fields"].get("flags", {}).get("options", [])
    return {
        "type": "object",
        "properties": {
            "assignment_id": {"type": "string", "description": "From get_next_record."},
            "manual_version": {"type": "string", "description": "The version string returned by get_guidelines."},
            "answers": {
                "type": "object", "description": "Answers keyed by question id, only for questions on the decision path.",
                "propertyNames": {"enum": ids},
                "additionalProperties": {
                    "type": "object",
                    "properties": {
                        "answer": {"enum": ["yes", "no", "unclear"]},
                        "quote": {"type": "string", "description": "Exact words from the title or abstract; required for yes at Q1-Q7."},
                        "codes": {"type": "array", "items": {"type": "string"}, "description": "List codes; required for yes at Q3-Q7."},
                    },
                    "required": ["answer"],
                },
            },
            "other_stages": {"type": "array", "items": {"enum": stages}, "description": "Other stages covered in depth, besides the primary."},
            "flags": {"type": "array", "items": {"enum": flags}},
            "note": {"type": "string", "description": "Optional: one line on anything uncertain."},
            "model": {"type": "string", "description": "Your model name and version, as you know them."},
        },
        "required": ["assignment_id", "manual_version", "answers", "model"],
    }


# ---------- checking a rating ----------

_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                        "‐": "-", "‑": "-", " ": " "})


def _norm(s):
    s = unicodedata.normalize("NFKC", s or "").translate(_TRANS).lower()
    return re.sub(r"\s+", " ", s).strip()


def quote_found(quote, *texts):
    """Every part of the quote (parts joined by '...' or the ellipsis sign) appears in the texts."""
    hay = _norm(" \n ".join(t or "" for t in texts))
    parts = [p.strip(" .,;:") for p in re.split(r"\.\.\.|…", _norm(quote))]
    parts = [p for p in parts if p]
    return bool(parts) and all(p in hay for p in parts)


def check_rating(cfg, record, answers):
    """Validate answers against the tree, quotes and list codes. Returns (result, problems)."""
    path = {k: (v or {}).get("answer") for k, v in answers.items()}
    res = dtree.evaluate(cfg["tree"], path)  # raises TreeError naming the next question
    lists = cfg.get("lists") or {}
    route_codes = {i["code"] for i in lists.get("R", {}).get("items", [])}
    inclusion = {q["id"]: q for s in cfg["tree"]["inclusion"] for q in (s["questions"] if "group" in s else [s])}
    problems = []
    for qid, ans in res["path"].items():
        if qid not in inclusion or ans != "yes":
            continue
        a = answers[qid]
        if not quote_found(a.get("quote", ""), record.get("title"), record.get("abstract")):
            problems.append(f"{qid}: the quote must be words copied exactly from the title or abstract")
        lst = inclusion[qid].get("list")
        if lst:
            allowed = {i["code"] for i in lists[lst]["items"]} | (route_codes if lst in ("F", "B", "P") else set())
            codes = a.get("codes") or []
            if not codes:
                problems.append(f"{qid}: give the codes from list {lst} that apply")
            bad = [c for c in codes if c not in allowed]
            if bad:
                problems.append(f"{qid}: unknown codes {', '.join(bad)} (use list {lst}"
                                + (" or list R" if lst in ("F", "B", "P") else "") + ")")
    return res, problems
