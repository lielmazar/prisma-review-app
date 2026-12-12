"""The versioned prompt store.

Texts live in the repository under prompts/ (one file per kind) and, once pushed, in the app's Prompt versions
registry with their SHA-256. A push adds a new version only when a file's text changed. Freezing happens at the
lock (python -m pipeline lock); a frozen version can never change.

  prompts/screening.md         title-and-abstract screening (system prompt)
  prompts/fulltext.md          full-text screening and extraction
  prompts/synthesis.md         stage-by-stage synthesis
  prompts/query_writer.md      strategy 5: the model writes its own OpenAlex query
  (AI raters of the candidate domain reviews read the screening manual the app renders, versioned by the app.)
  prompts/queries/s1.txt       strategy 1 Boolean query (OpenAlex parameters)
  prompts/queries/s2.txt       strategy 2 keyword-topic query
  prompts/queries/s3.txt       strategy 3 text the pool is ranked against
  prompts/queries/s6.txt       strategy 6 broad filter
"""
import hashlib
import json
import os
import re
import time

from pipeline import common

FILES = {"screening": "screening.md", "fulltext": "fulltext.md", "synthesis": "synthesis.md",
         "query_writer": "query_writer.md",
         "query_s1": "queries/s1.txt", "query_s2": "queries/s2.txt", "query_s3": "queries/s3.txt", "query_s6": "queries/s6.txt"}
PROMPTS_DIR = os.path.join(common.ROOT, "prompts")


def push(args):
    store = common.store_from(args)
    folder = args.dir or PROMPTS_DIR
    existing = common.items(store, "prompt_versions")
    added = []
    with common.Job(store, "queries", "prompt push", vars(args)) as job:
        for kind, fn in FILES.items():
            path = os.path.join(folder, fn)
            if not os.path.exists(path):
                continue
            text = open(path, encoding="utf-8").read().strip()
            if not text or "TODO" in text.splitlines()[0]:
                common.say(f"{fn}: skipped (empty or marked TODO)")
                continue
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            mine = [p for p in existing if (p.get("kind") or "screening") == kind]
            if any(p.get("sha256") == sha for p in mine):
                common.say(f"{fn}: unchanged")
                continue
            ver = f"v{len(mine) + 1}"
            iid = f"{kind}-{ver}".replace("_", "-")
            common.put_item(store, "prompt_versions", iid, {"kind": kind, "version": ver, "text": text,
                                                            "date": time.strftime("%Y-%m-%d"), "note": args.note or ""})
            added.append(f"{kind} {ver} ({sha[:12]}…)")
            common.say(f"{fn}: pushed as {kind} {ver}, SHA-256 {sha[:12]}…")
        job.rec["summary"] = ", ".join(added) or "nothing changed"


def list_(args):
    store = common.store_from(args)
    for p in common.items(store, "prompt_versions"):
        common.say(f"{(p.get('kind') or 'screening'):13} {p['version']:5} {'frozen' if p.get('frozen') else '      '} "
                   f"{p['sha256'][:12]}  {p['date']}  {p.get('dev_sensitivity') if p.get('dev_sensitivity') is not None else ''}")


# ---------------------------------------------------------------- drafting prompts from the tree
def _fix(text):
    for a, b in (("the review", "the study"), ("The review", "The study"), ("a review", "a study"), ("reviews", "studies")):
        text = text.replace(a, b)
    return text


def render_lists(cfg, primary=True):
    out = []
    for code, lst in (cfg.get("lists") or {}).items():
        out.append(f"List {code}: {lst['title']}\n{_fix(lst.get('intro', '')) if primary else lst.get('intro', '')}")
        for it in lst.get("items", []):
            ex = f" (e.g. {it['examples']})" if it.get("examples") else ""
            out.append(f"- {it['code']} {it['name']}{ex}")
        out.append("")
    return "\n".join(out)


def render_questions(tree):
    from backend import tree as dtree
    lines = []
    for step in tree["inclusion"]:
        qs = step["questions"] if "group" in step else [step]
        if "group" in step:
            lines.append(f"Group {step['group']}: asked in order until one is answered yes; all no excludes.")
        for q in qs:
            extra = f" Excludes on {q['exclude_on']}." if q.get("exclude_on") else ""
            lines.append(f"{q['id']}. {q['q']} ({q.get('help', '')}){extra}")
    lines.append("\nStage questions (only for records that pass every eligibility question), answered yes or no in order; "
                 "the first yes sets the primary stage:")
    for n in tree["stage"]:
        lines.append(f"{n['id']}. {n['q']} ({n.get('help', '')})")
    assert dtree.questions(tree)
    return "\n".join(lines)


def screening_text(cfg):
    ids = [q["id"] for q in __import__("backend.tree", fromlist=["questions"]).questions(cfg["tree"])]
    ans = {i: ("yes" if i.startswith("Q") else "no") for i in ids}
    ans.update({"Q7": "no", "S3": "yes"})
    example = json.dumps({"answers": ans, "quote": "short quotation behind the deciding answer"})
    return f"""You screen records for a systematic review of machine learning and AI in sustainable hydrocarbon fuels.
Decide from the title and abstract only. Do not use outside knowledge about the record.

Answer each question yes, no or unclear (stage questions: yes or no). Answer unclear only when the title and
abstract do not say. Answer every question, even after one that would exclude the record.

{render_questions(cfg['tree'])}

{render_lists(cfg)}
Reply with one JSON object and nothing else, in this form:
{example}
"""


def draft(args):
    """Write first drafts of the prompts from the primary-study tree and lists into prompts/ (existing files are kept)."""
    cfg = json.load(open(os.path.join(common.ROOT, "queues", "test-sample", "queue.json"), encoding="utf-8"))
    os.makedirs(os.path.join(PROMPTS_DIR, "queries"), exist_ok=True)
    texts = {"screening": screening_text(cfg)}
    for kind, text in texts.items():
        path = os.path.join(PROMPTS_DIR, FILES[kind])
        if os.path.exists(path) and not args.overwrite:
            common.say(f"{FILES[kind]} exists; kept (use --overwrite)")
            continue
        open(path, "w", encoding="utf-8").write(text)
        common.say(f"wrote {path}")


def parse_json(text):
    """The first JSON object in a model's reply."""
    m = re.search(r"\{.*\}", text or "", flags=re.S)
    if not m:
        raise ValueError("no JSON object in the reply")
    s = m.group(0)
    for end in range(len(s), 0, -1):
        if s[end - 1] != "}":
            continue
        try:
            return json.loads(s[:end])
        except ValueError:
            continue
    raise ValueError("the reply's JSON does not parse")
