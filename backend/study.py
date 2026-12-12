"""The study layer: everything the paper needs beyond screening queues.

- a study plan whose steps compute their own progress from stored data (the homepage),
- registries the paper reports (search runs, prompt versions, models, model runs, nominations,
  synthesis claims, decisions, deviations) as small JSON records,
- the seed/evaluation split of the confirmed domain reviews and the lock of the human reference set,
- the outcomes of Section 3.8, computed from model-run outputs and the reconciled human labels.

Key layout:
  study/settings.json                     single facts the paper states (registration DOI, second screener, ...)
  study/c/<collection>/<id>.json          registry items
  study/c/model_runs/<id>.out.json        a run's outputs (screening decisions, included works, extraction)
  study/c/search_runs/<id>.ids.json       the work IDs a search strategy retrieved
  study/split.json                        seed/evaluation split of the confirmed domain reviews
  study/locks/<name>.json                 hash of the locked labels; locked queues refuse new human decisions
  audit/study/<ts>-<sub>-<what>.json      append-only log of every change
"""
import hashlib
import json
import math
import random
import re
import time
from collections import Counter, defaultdict

try:
    from . import stats
except ImportError:
    import stats

DOMAIN_Q = "domain-reviews"
KNOWN_Q = "known-items"
TEST_Q = "test-sample"
DEV_Q = "dev-sample"
EXTRACT_Q = "extraction-reference"
REFERENCE_QUEUES = [DOMAIN_Q, KNOWN_Q, TEST_Q, DEV_Q, EXTRACT_Q]
AI_PREFIX = "ai-"
FN_WEIGHT = 10  # a missed study counts 10 times a false inclusion (protocol, cost-weighted MCC)

STRATEGIES = {
    "s1": "1. Boolean keyword", "s2": "2. Keywords and topics", "s3": "3. Semantic",
    "s4": "4. Citation chaining", "s5": "5. LLM-written query", "s6": "6. Broad filter and LLM screen",
}
STAGES = {
    "BROAD": "Whole chain", "USE": "Use: engines, combustion, emissions", "PROP": "Fuel properties and design",
    "SYS": "System level", "CHEM": "Chemical production", "BIO": "Biochemical production",
    "THERMO": "Thermochemical production",
}


class StudyError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------- settings
SETTINGS = [
    ("registration_doi", "OSF registration DOI", "text"),
    ("registration_date", "Registration date", "date"),
    ("second_screener", "Second human screener", "text"),
    ("snapshot_release", "OpenAlex snapshot release used", "text"),
    ("pool_size", "Broad pool size (strategy 6)", "int"),
    ("cost_cap_usd", "Cost cap (US$)", "number"),
    ("review_written", "Review section written from the frozen pipeline", "bool"),
    ("deposit_doi", "Data and code deposit DOI", "text"),
    ("submitted_date", "Submitted to the journal", "date"),
    ("paper_url", "Link to the paper draft", "url"),
]

# ---------------------------------------------------------------- registries
# field: (name, label, type, options-or-None, required)
COLLECTIONS = {
    "nominations": {
        "label": "Expert-nominated studies", "writer": "reviewer",
        "fields": [("doi", "DOI", "text", None, True), ("title", "Title", "text", None, True),
                   ("stage", "Value-chain stage", "choice", STAGES, True), ("reason", "Why it belongs", "longtext", None, False),
                   ("status", "Status", "choice", {"nominated": "Nominated", "added": "Added to known studies", "rejected": "Rejected"}, False)]},
    "search_runs": {
        "label": "Search runs", "writer": "admin",
        "fields": [("strategy", "Strategy", "choice", STRATEGIES, True), ("model", "Model (strategy 5 only)", "ref:models", None, False),
                   ("query", "Query or OQL text", "longtext", None, True), ("run_date", "Run date", "date", None, True),
                   ("snapshot", "Snapshot release", "text", None, False), ("n_records", "Records retrieved", "int", None, False),
                   ("rerun", "Re-run three months later", "bool", None, False), ("note", "Note", "longtext", None, False)]},
    "prompt_versions": {
        "label": "Prompt versions", "writer": "admin",
        "fields": [("version", "Version", "text", None, True), ("text", "Prompt text", "longtext", None, True),
                   ("date", "Date", "date", None, True), ("dev_sensitivity", "Sensitivity on the development sample", "number", None, False),
                   ("frozen", "Frozen for the test runs", "bool", None, False), ("note", "What changed", "longtext", None, False)]},
    "models": {
        "label": "Models", "writer": "admin",
        "fields": [("name", "Model", "text", None, True), ("version_id", "Exact version identifier", "text", None, True),
                   ("kind", "Kind", "choice", {"proprietary": "Proprietary", "open": "Open weights", "baseline": "Non-AI baseline"}, True),
                   ("provider", "Provider or source", "text", None, False), ("access_date", "Access date", "date", None, False),
                   ("settings", "Temperature, seed and other settings", "text", None, False),
                   ("rater", "Also rates the 254 domain reviews (model test)", "bool", None, False)]},
    "model_runs": {
        "label": "Model runs", "writer": "admin",
        "fields": [("strategy", "Strategy", "choice", STRATEGIES, True), ("model", "Model", "ref:models", None, True),
                   ("repeat", "Repeat", "choice", {"1": "1", "2": "2", "3": "3"}, True),
                   ("prompt_version", "Prompt version", "ref:prompt_versions", None, False),
                   ("status", "Status", "choice", {"planned": "Planned", "running": "Running", "done": "Done", "failed": "Failed"}, True),
                   ("finished", "Finished", "date", None, False), ("records_screened", "Records screened", "int", None, False),
                   ("cost_usd", "Cost (US$)", "number", None, False), ("note", "Note", "longtext", None, False)]},
    "claims": {
        "label": "Synthesis claims checked", "writer": "reviewer",
        "fields": [("run", "Model run", "ref:model_runs", None, False), ("claim", "Claim", "longtext", None, True),
                   ("dois", "Cited DOIs", "text", None, False),
                   ("verdict", "Verdict", "choice", {"unchecked": "Not checked yet", "supported": "Supported",
                                                     "partly": "Partly supported", "unsupported": "Not supported"}, True),
                   ("note", "Note", "longtext", None, False)]},
    "decision_log": {
        "label": "Decisions", "writer": "admin",
        "fields": [("title", "Decision", "text", None, True), ("text", "What was decided", "longtext", None, True),
                   ("date", "Date", "date", None, True),
                   ("status", "Status", "choice", {"open": "Open", "adopted": "Adopted", "changed": "Changed", "superseded": "Superseded"}, True)]},
    "deviations": {
        "label": "Deviations from the protocol", "writer": "admin",
        "fields": [("date", "Date", "date", None, True), ("change", "Change", "longtext", None, True),
                   ("reason", "Reason", "longtext", None, True), ("effect", "Expected effect on the results", "longtext", None, True),
                   ("amendment", "Registration amendment (DOI or link)", "text", None, False)]},
}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean(spec, raw, store):
    out = {}
    for name, label, typ, opts, req in spec:
        v = raw.get(name)
        if v in ("", None):
            v = None
        elif typ in ("text", "url"):
            v = str(v)[:500]
        elif typ == "longtext":
            v = str(v)[:20000]
        elif typ == "date":
            v = str(v)[:10]
            if not DATE_RE.match(v):
                raise StudyError(400, f"{label}: use the form YYYY-MM-DD")
        elif typ == "int":
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise StudyError(400, f"{label} must be a whole number")
        elif typ == "number":
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise StudyError(400, f"{label} must be a number")
        elif typ == "bool":
            v = bool(v) and v not in ("false", "0", "no")
        elif typ == "choice":
            v = str(v)
            if v not in opts:
                raise StudyError(400, f"{label}: not one of the allowed values")
        elif typ.startswith("ref:"):
            v = str(v)
            if not ID_RE.match(v) or store.get_json(f"study/c/{typ[4:]}/{v}.json") is None:
                raise StudyError(400, f"{label}: no such item")
        if req and v is None:
            raise StudyError(400, f"{label} is required")
        out[name] = v
    return out


def _audit(store, user, what, obj):
    ts = now()
    store.put_json(f"audit/study/{ts}-{user['sub']}-{what}.json", {"event": what, "by": user["email"], "ts": ts, **obj})


def _need(user, writer):
    if writer == "admin" and not user["admin"]:
        raise StudyError(403, "admins only")
    if writer == "reviewer" and not (user["admin"] or user["reviewer"]):
        raise StudyError(403, "reviewers and admins only")


def schema(store, user, **_):
    return {"collections": {k: {"label": v["label"], "writer": v["writer"],
                                "fields": [{"name": f[0], "label": f[1], "type": f[2], "options": f[3], "required": f[4]}
                                           for f in v["fields"]]} for k, v in COLLECTIONS.items()},
            "settings": [{"name": n, "label": l, "type": t} for n, l, t in SETTINGS],
            "strategies": STRATEGIES, "stages": STAGES}


def items(store, name):
    pre = f"study/c/{name}/"
    keys = [k for k in store.list_keys(pre) if k.endswith(".json") and k.count("/") == 3
            and not k.endswith(".out.json") and not k.endswith(".ids.json")]
    out = [v for v in store.get_many(keys).values() if v]
    return sorted(out, key=lambda v: v.get("created", ""))


def list_items(store, user, c, **_):
    if c not in COLLECTIONS:
        raise StudyError(404, "no such registry")
    return items(store, c)


def put_item(store, user, c, iid, body, **_):
    if c not in COLLECTIONS:
        raise StudyError(404, "no such registry")
    spec = COLLECTIONS[c]
    _need(user, spec["writer"])
    if iid == "new":
        iid = time.strftime("%Y%m%d%H%M%S", time.gmtime()) + "-" + hashlib.sha1(f"{time.time()}{user['sub']}".encode()).hexdigest()[:6]
    if not ID_RE.match(iid):
        raise StudyError(404, "no such item")
    key = f"study/c/{c}/{iid}.json"
    old = store.get_json(key)
    if old and spec["writer"] == "reviewer" and not user["admin"] and old.get("by") != user["email"]:
        raise StudyError(403, "only its author or an admin can change this item")
    obj = _clean(spec["fields"], body or {}, store)
    if c == "prompt_versions":
        obj["sha256"] = hashlib.sha256(obj["text"].encode("utf-8")).hexdigest()
        if old and old.get("frozen"):
            raise StudyError(409, "a frozen prompt version cannot be changed; add a new version")
    if c == "claims" and obj.get("verdict") != "unchecked":
        obj["checked_by"], obj["checked"] = user["email"], now()
    obj.update({"id": iid, "created": (old or {}).get("created") or now(), "updated": now(),
                "by": (old or {}).get("by") or user["email"]})
    store.put_json(key, obj)
    _audit(store, user, f"{c}-{iid}", obj)
    return obj


def put_search_ids(store, user, iid, body, **_):
    _need(user, "admin")
    run = store.get_json(f"study/c/search_runs/{iid}.json") if ID_RE.match(iid) else None
    if run is None:
        raise StudyError(404, "no such search run")
    ids = sorted({norm_id(x) for x in (body.get("ids") or []) if norm_id(x)})
    store.put_json(f"study/c/search_runs/{iid}.ids.json", ids)
    run["n_ids"] = len(ids)
    run["ids_sha256"] = hashlib.sha256("\n".join(ids).encode()).hexdigest()
    store.put_json(f"study/c/search_runs/{iid}.json", run)
    _audit(store, user, f"search_ids-{iid}", {"n": len(ids), "sha256": run["ids_sha256"]})
    return {"n": len(ids), "sha256": run["ids_sha256"]}


def put_run_outputs(store, user, iid, body, **_):
    """Outputs of a model run: screening decisions on sample records (by queue record id),
    the works it finally included (OpenAlex IDs or DOIs), and extracted fields (by queue record id)."""
    _need(user, "admin")
    run = store.get_json(f"study/c/model_runs/{iid}.json") if ID_RE.match(iid) else None
    if run is None:
        raise StudyError(404, "no such model run")
    scr = body.get("screening") or {}
    out = {
        "screening": {str(k): v for k, v in scr.items() if v in ("include", "exclude")},
        "included": sorted({norm_id(x) for x in (body.get("included") or []) if norm_id(x)}),
        "extraction": {str(k): {f: str(x)[:2000] for f, x in (v or {}).items()} for k, v in (body.get("extraction") or {}).items()},
        "uploaded": now(), "by": user["email"],
    }
    store.put_json(f"study/c/model_runs/{iid}.out.json", out)
    run["outputs"] = {"screening": len(out["screening"]), "included": len(out["included"]), "extraction": len(out["extraction"])}
    store.put_json(f"study/c/model_runs/{iid}.json", run)
    _audit(store, user, f"run_outputs-{iid}", run["outputs"])
    return run["outputs"]


def get_settings(store, user, **_):
    return store.get_json("study/settings.json", {})


def put_settings(store, user, body, **_):
    _need(user, "admin")
    cur = store.get_json("study/settings.json", {})
    spec = [(n, l, t, None, False) for n, l, t in SETTINGS]
    new = _clean(spec, {**cur, **(body or {})}, store)
    store.put_json("study/settings.json", new)
    _audit(store, user, "settings", new)
    return new


# ---------------------------------------------------------------- identities
def norm_id(x):
    """A work's identity across OpenAlex IDs, DOIs and queue records: 'W123' or 'doi:10.x/y' (lower case)."""
    if isinstance(x, dict):
        oa = ((x.get("meta") or {}).get("openalex_id") or x.get("openalex_id") or "").strip()
        if oa:
            return norm_id(oa)
        return norm_id(x.get("doi") or "")
    s = str(x or "").strip()
    m = re.search(r"(?:^|/)(W\d+)$", s)
    if m:
        return m.group(1)
    s = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", s, flags=re.I).strip().lower()
    return "doi:" + s if s.startswith("10.") else ""


def ids_of(rec):
    """Every identity a queue record carries (OpenAlex ID and DOI)."""
    out = set()
    oa = (rec.get("meta") or {}).get("openalex_id") or rec.get("openalex_id")
    if oa:
        out.add(norm_id(oa))
    if rec.get("doi"):
        out.add(norm_id(rec["doi"]))
    return {i for i in out if i}


# ---------------------------------------------------------------- queue reading (no import cycle with app)
def _queue(store, q):
    return store.get_json(f"queues/{q}/queue.json"), store.get_json(f"queues/{q}/records.json", [])


def _decisions(store, q):
    pre = f"queues/{q}/decisions/"
    keys = [k for k in store.list_keys(pre) if k.endswith(".json")]
    out = defaultdict(dict)
    for k, v in store.get_many(keys).items():
        if v:
            sub, rid = k[len(pre):-5].split("/", 1)
            out[rid][sub] = v
    return out


def _finals(store, q):
    pre = f"queues/{q}/final/"
    keys = [k for k in store.list_keys(pre) if k.endswith(".json")]
    return {k[len(pre):-5]: v for k, v in store.get_many(keys).items() if v}


def queue_progress(store, q):
    cfg, recs = _queue(store, q)
    if cfg is None:
        return {"exists": False, "records": 0, "both": 0, "final": 0}
    need = cfg.get("reviewers_required", 2)
    decs, fins = _decisions(store, q), _finals(store, q)
    ids = {r["id"] for r in recs}
    both = sum(1 for rid in ids if len([s for s in decs.get(rid, {}) if not s.startswith(AI_PREFIX)]) >= need)
    ai = Counter()
    for rid in ids:
        for s, v in decs.get(rid, {}).items():
            if s.startswith(AI_PREFIX):
                ai[v.get("reviewer", s)] += 1
    return {"exists": True, "title": cfg.get("title"), "records": len(ids), "both": both,
            "final": len([r for r in fins if r in ids]), "need": need, "ai": dict(ai),
            "locked": is_locked(store, q)}


# ---------------------------------------------------------------- split and lock
def get_split(store, user, **_):
    return store.get_json("study/split.json") or {}


def put_split(store, user, body, **_):
    """Half of each stage's confirmed reviews become seeds, half evaluation reviews (random, recorded seed).
    A stage with a single review keeps it for evaluation. Drawn once."""
    _need(user, "admin")
    if store.get_json("study/split.json"):
        raise StudyError(409, "the split has already been drawn")
    try:
        seed = int(body.get("seed"))
    except (TypeError, ValueError):
        raise StudyError(400, "give a whole-number seed")
    cfg, recs = _queue(store, DOMAIN_Q)
    fins = _finals(store, DOMAIN_Q)
    pend = [r["id"] for r in recs if r["id"] not in fins]
    if not recs or pend:
        raise StudyError(409, f"{len(pend)} candidate reviews are not yet reconciled")
    pf = (cfg or {}).get("tree_field", "primary")
    by_stage = defaultdict(list)
    for r in recs:
        f = fins[r["id"]]
        if f["decision"] == "include":
            by_stage[(f.get("fields") or {}).get(pf) or "unassigned"].append(r["id"])
    rng = random.Random(seed)
    out = {"seed": seed, "drawn": now(), "by": user["email"], "stages": {}}
    for st in sorted(by_stage):
        ids = sorted(by_stage[st])
        rng.shuffle(ids)
        k = len(ids) // 2  # floor: with one review, it goes to evaluation
        out["stages"][st] = {"seed": sorted(ids[:k]), "evaluation": sorted(ids[k:])}
    store.put_json("study/split.json", out)
    _audit(store, user, "split", out)
    return out


def is_locked(store, q):
    for k in store.list_keys("study/locks/"):
        lk = store.get_json(k) or {}
        if q in lk.get("queues", []):
            return True
    return False


def labels_snapshot(store, queues):
    snap = {"queues": {}, "split": store.get_json("study/split.json"),
            "nominations": [{k: v for k, v in n.items() if k not in ("updated",)} for n in items(store, "nominations")]}
    for q in queues:
        snap["queues"][q] = {rid: {k: f.get(k) for k in ("decision", "fields", "note")} for rid, f in sorted(_finals(store, q).items())}
    return snap


def put_lock(store, user, name, body, **_):
    _need(user, "admin")
    if not re.match(r"^[a-z0-9-]{1,40}$", name):
        raise StudyError(404, "bad lock name")
    if store.get_json(f"study/locks/{name}.json"):
        raise StudyError(409, "already locked")
    queues = [q for q in (body.get("queues") or REFERENCE_QUEUES) if q in REFERENCE_QUEUES]
    snap = labels_snapshot(store, queues)
    blob = json.dumps(snap, sort_keys=True, ensure_ascii=False).encode("utf-8")
    lk = {"name": name, "queues": queues, "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob),
          "counts": {q: len(snap["queues"][q]) for q in queues}, "locked": now(), "by": user["email"]}
    store.put_json(f"study/locks/{name}.json", lk)
    store.put_json(f"study/locks-data/{name}.json", snap)
    _audit(store, user, f"lock-{name}", lk)
    return lk


def list_locks(store, user, **_):
    return [store.get_json(k) for k in store.list_keys("study/locks/") if k.endswith(".json")]


# ---------------------------------------------------------------- outcomes
def _rate(k, n):
    return {"k": k, "n": n, "value": round(k / n, 4) if n else None, "ci95": stats.wilson(k, n)}


def mcc(tp, fp, fn, tn):
    d = math.sqrt((tp + fp) * (tp + fn) * (tn + fp) * (tn + fn))
    return round((tp * tn - fp * fn) / d, 4) if d else None


def confusion(pred, truth):
    """pred, truth: {rid: 'include'|'exclude'}; scored on records in both."""
    tp = fp = fn = tn = 0
    for rid, t in truth.items():
        p = pred.get(rid)
        if p is None:
            continue
        if t == "include":
            tp += p == "include"
            fn += p == "exclude"
        else:
            fp += p == "include"
            tn += p == "exclude"
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": tp + fp + fn + tn,
            "sensitivity": _rate(tp, tp + fn), "specificity": _rate(tn, tn + fp),
            "precision": _rate(tp, tp + fp), "mcc": mcc(tp, fp, fn, tn),
            # cost-weighted MCC as registered: the MCC of the matrix with false negatives counted FN_WEIGHT times
            "mcc_cost_weighted": mcc(tp, fp, FN_WEIGHT * fn, tn)}


def truth_of(store, q):
    """Reconciled human labels of a queue as include/exclude; 'unsure' finals are left out and counted."""
    fins = _finals(store, q)
    t = {rid: f["decision"] for rid, f in fins.items() if f["decision"] in ("include", "exclude")}
    return t, sum(1 for f in fins.values() if f["decision"] not in ("include", "exclude"))


def outcomes(store, user, **_):
    _need(user, "admin")
    models = {m["id"]: m for m in items(store, "models")}
    runs = [r for r in items(store, "model_runs")]
    outs = {r["id"]: store.get_json(f"study/c/model_runs/{r['id']}.out.json") or {} for r in runs}
    label = lambda r: f"{STRATEGIES.get(r['strategy'], r['strategy'])} · {models.get(r['model'], {}).get('name', r['model'])} · repeat {r['repeat']}"
    res = {"fn_weight": FN_WEIGHT}

    # validity (question 3): each run against the reconciled test sample
    truth, unsure = truth_of(store, TEST_Q)
    res["test_sample"] = {"labelled": len(truth), "unsure_left_out": unsure,
                          "include": sum(v == "include" for v in truth.values())}
    res["validity"] = [{"run": r["id"], "label": label(r), "model_kind": models.get(r["model"], {}).get("kind"),
                        **confusion(outs[r["id"]].get("screening") or {}, truth)}
                       for r in runs if (outs[r["id"]].get("screening"))]

    # repeatability (question 1): repeats of one strategy and model
    groups = defaultdict(list)
    for r in runs:
        if outs[r["id"]].get("screening") or outs[r["id"]].get("included"):
            groups[(r["strategy"], r["model"])].append(r)
    rep = []
    for (s, m), rs in sorted(groups.items()):
        if len(rs) < 2:
            continue
        scr = [outs[r["id"]].get("screening") or {} for r in rs]
        common = sorted(set.intersection(*[set(x) for x in scr])) if all(scr) else []
        fl = stats.fleiss([[x[rid] for x in scr] for rid in common]) if common else None
        changed = sum(1 for rid in common if len({x[rid] for x in scr}) > 1)
        inc = [set(outs[r["id"]].get("included") or []) for r in rs]
        jac = [len(a & b) / len(a | b) for i, a in enumerate(inc) for b in inc[i + 1:] if a | b]
        rep.append({"strategy": STRATEGIES.get(s, s), "model": models.get(m, {}).get("name", m), "repeats": len(rs),
                    "common_records": len(common), "fleiss": fl, "changed": _rate(changed, len(common)),
                    "jaccard_mean": round(sum(jac) / len(jac), 4) if jac else None})
    res["repeatability"] = rep

    # recall (question 2): included works against the known-study lists, per stage
    kcfg, krecs = _queue(store, KNOWN_Q)
    kfin = _finals(store, KNOWN_Q)
    pf = (kcfg or {}).get("tree_field", "primary")
    known = {}  # identity set -> stage
    for r in krecs:
        f = kfin.get(r["id"])
        if f and f["decision"] == "include":
            known[frozenset(ids_of(r))] = (f.get("fields") or {}).get(pf) or "unassigned"
    for n in items(store, "nominations"):
        if n.get("status") == "added" and norm_id(n.get("doi")):
            known.setdefault(frozenset({norm_id(n["doi"])}), n.get("stage") or "unassigned")
    by_stage = Counter(known.values())
    res["known"] = {"total": len(known), "by_stage": dict(by_stage)}

    def recall_of(found):
        hit = Counter(st for ids, st in known.items() if ids & found)
        return {"overall": _rate(sum(hit.values()), len(known)),
                "by_stage": {st: _rate(hit[st], by_stage[st]) for st in sorted(by_stage)}}
    res["recall_runs"] = [{"run": r["id"], "label": label(r), **recall_of(set(outs[r["id"]].get("included") or []))}
                          for r in runs if outs[r["id"]].get("included")]
    sres = []
    for s in items(store, "search_runs"):
        ids = set(store.get_json(f"study/c/search_runs/{s['id']}.ids.json") or [])
        if ids:
            sres.append({"search": s["id"], "strategy": STRATEGIES.get(s["strategy"], s["strategy"]),
                         "rerun": bool(s.get("rerun")), "retrieved": len(ids), **recall_of(ids)})
    res["recall_searches"] = sres

    # model rating test: each AI rater on the domain reviews against the reconciled human decision
    decs, fins = _decisions(store, DOMAIN_Q), _finals(store, DOMAIN_Q)
    raters = defaultdict(list)
    for rid, d in decs.items():
        for s, v in d.items():
            if s.startswith(AI_PREFIX) and rid in fins:
                raters[v.get("reviewer", s)].append((v["decision"], fins[rid]["decision"]))
    res["rating_test"] = [{"rater": k, **(stats.cohen([a for a, _ in v], [b for _, b in v]) or {})} for k, v in sorted(raters.items())]

    # extraction accuracy: field by field, exact match after normalising case and spaces
    ecfg, _ = _queue(store, EXTRACT_Q)
    efin = _finals(store, EXTRACT_Q)
    fields = [f["name"] for f in (ecfg or {}).get("extract_fields", [])]
    norm = lambda s: re.sub(r"\s+", " ", str(s or "")).strip().lower()
    ext = []
    for r in runs:
        mex = outs[r["id"]].get("extraction") or {}
        if not mex:
            continue
        per = {}
        for f in fields:
            pairs = [(norm((mex.get(rid) or {}).get(f)), norm(((fin.get("fields") or {}).get(f) or {}).get("value")))
                     for rid, fin in efin.items() if rid in mex]
            per[f] = _rate(sum(a == b for a, b in pairs if b), sum(1 for _, b in pairs if b))
        ext.append({"run": r["id"], "label": label(r), "fields": per})
    res["extraction"] = ext

    cl = items(store, "claims")
    checked = [c for c in cl if c.get("verdict") not in (None, "unchecked")]
    res["claims"] = {"total": len(cl), "checked": len(checked),
                     "supported": _rate(sum(c["verdict"] == "supported" for c in checked), len(checked)),
                     "by_verdict": dict(Counter(c["verdict"] for c in checked))}
    return res


# ---------------------------------------------------------------- the plan (homepage)
def _st(done, total, started=None):
    if total and done >= total:
        return "done"
    if done or started:
        return "in progress"
    return "not started"


def plan(store, user, **_):
    s = store.get_json("study/settings.json", {})
    qp = {q: queue_progress(store, q) for q in REFERENCE_QUEUES}
    split = store.get_json("study/split.json")
    locks = list_locks(store, user)
    models = items(store, "models")
    prompts = items(store, "prompt_versions")
    runs = items(store, "model_runs")
    searches = items(store, "search_runs")
    noms = items(store, "nominations")
    claims = items(store, "claims")
    devs = items(store, "deviations")
    llms = [m for m in models if m.get("kind") in ("proprietary", "open")]
    raters = [m for m in llms if m.get("rater")]
    llm_ids = {m["id"] for m in llms}
    base_ids = {m["id"] for m in models if m.get("kind") == "baseline"}

    def qstep(q, what):
        p = qp[q]
        if not p["exists"] or not p["records"]:
            return {"done": 0, "total": 0, "status": "not started", "detail": "records not loaded yet"}
        return {"done": p["both"], "total": p["records"], "status": "done" if p["final"] >= p["records"] else _st(p["both"], p["records"] + 1),
                "detail": f"{p['both']} of {p['records']} {what} decided by both people · {p['final']} reconciled"
                          + (" · locked" if p["locked"] else "")}

    dom = qp[DOMAIN_Q]
    ai_done = dom.get("ai", {}) if dom["exists"] else {}
    n_ai = max(len(raters), len(ai_done), 1)
    strategies_run = {x["strategy"] for x in searches if not x.get("rerun") and x.get("n_ids")}
    s5_models = {x.get("model") for x in searches if x["strategy"] == "s5" and x.get("n_ids")}
    s_done = len(strategies_run - {"s5"}) + (1 if llm_ids and llm_ids <= s5_models else 0)
    runs_done = [r for r in runs if r.get("status") == "done" and r.get("model") in llm_ids]
    base_done = [r for r in runs if r.get("status") == "done" and r.get("model") in base_ids]
    frozen = [p for p in prompts if p.get("frozen")]
    ref_lock = next((l for l in locks if l and l.get("name") == "reference"), None)
    test_done = qp[TEST_Q]["exists"] and qp[TEST_Q]["records"] and qp[TEST_Q]["final"] >= qp[TEST_Q]["records"]
    checked = [c for c in claims if c.get("verdict") not in (None, "unchecked")]

    steps = [
        # phase, id, title, paper sections, progress
        ("Reference set", "register", "Register the protocol on OSF", ["3.1"],
         {"done": int(bool(s.get("registration_doi"))), "total": 1, "detail": s.get("registration_doi") or "registration DOI not recorded"}),
        ("Reference set", "screener", "Name the second human screener", ["Title page", "CRediT"],
         {"done": int(bool(s.get("second_screener"))), "total": 1, "detail": s.get("second_screener") or "not named yet"}),
        ("Reference set", "domain", "Two people confirm the 254 candidate domain reviews", ["4.1"], qstep(DOMAIN_Q, "reviews")),
        ("Reference set", "ai-rating", "AI raters rate the 254 candidate reviews (model test)", ["4.4"],
         {"done": sum(ai_done.values()), "total": n_ai * dom.get("records", 0),
          "detail": " · ".join(f"{k}: {v}" for k, v in ai_done.items()) or "no AI rating yet"}),
        ("Reference set", "split", "Split confirmed reviews into seed and evaluation halves", ["4.1"],
         {"done": int(bool(split)), "total": 1,
          "detail": (f"seed {split['seed']}, drawn {split['drawn'][:10]}" if split else "waits for all 254 to be reconciled")}),
        ("Reference set", "known", "Two people screen the works cited by the evaluation reviews", ["4.1", "4.3"], qstep(KNOWN_Q, "works")),
        ("Reference set", "nominate", "Nominate known studies for stages with fewer than 20", ["4.1"],
         {"done": sum(1 for n in noms if n.get("status") == "added"), "total": 0,
          "detail": f"{len(noms)} nominated, {sum(1 for n in noms if n.get('status') == 'added')} added"}),
        ("Searches and samples", "pool", "Count the broad pool and set the cost cap", ["3.6"],
         {"done": int(bool(s.get("pool_size"))) + int(bool(s.get("cost_cap_usd"))), "total": 2,
          "detail": f"pool {s.get('pool_size') or '—'} · cap US${s.get('cost_cap_usd') or '—'}"}),
        ("Searches and samples", "search", "Run the six search strategies", ["4.1", "4.3"],
         {"done": s_done, "total": 6, "detail": ", ".join(STRATEGIES[k].split('. ')[1] for k in sorted(strategies_run)) or "none run yet"}),
        ("Searches and samples", "test", "Two people screen the test sample (1,000 records)", ["4.1", "4.4"], qstep(TEST_Q, "records")),
        ("Searches and samples", "dev", "Two people screen the development sample (200 records)", ["3.6"], qstep(DEV_Q, "records")),
        ("Searches and samples", "extract", "Two people extract 50 included studies", ["4.4"], qstep(EXTRACT_Q, "studies")),
        ("Searches and samples", "lock", "Lock and deposit the human reference set", ["3.4"],
         {"done": int(bool(ref_lock)), "total": 1,
          "detail": f"SHA-256 {ref_lock['sha256'][:12]}… on {ref_lock['locked'][:10]}" if ref_lock else "not locked"}),
        ("Prompt and models", "models", "Choose the two models (one proprietary, one open)", ["3.6"],
         {"done": len({m['kind'] for m in llms}), "total": 2, "detail": ", ".join(f"{m['name']} {m['version_id']}" for m in llms) or "none chosen"}),
        ("Prompt and models", "prompt", "Develop and freeze the prompt on the development sample", ["3.6"],
         {"done": int(bool(frozen)), "total": 1, "started": bool(prompts),
          "detail": (f"frozen: {frozen[-1]['version']} ({frozen[-1]['sha256'][:12]}…)" if frozen else f"{len(prompts)} versions, none frozen")}),
        ("Prompt and models", "runs", "Run 36 reviews: 6 strategies × 2 models × 3 repeats", ["4.2", "4.3", "4.4"],
         {"done": len(runs_done), "total": 36, "detail": f"{len(runs_done)} done, {sum(r.get('status') == 'running' for r in runs)} running"}),
        ("Prompt and models", "baselines", "Score the two non-AI baselines", ["4.4"],
         {"done": len(base_done), "total": 2, "detail": f"{len(base_done)} of 2"}),
        ("Evaluation and review", "claims", "Check a sample of synthesis claims against their sources", ["4.4"],
         {"done": len(checked), "total": len(claims), "detail": f"{len(checked)} of {len(claims)} checked"}),
        ("Evaluation and review", "rerun", "Re-run strategies 1–3 three months later", ["4.5"],
         {"done": len({x['strategy'] for x in searches if x.get('rerun') and x.get('n_ids')} & {'s1', 's2', 's3'}), "total": 3,
          "detail": "after the first runs"}),
        ("Evaluation and review", "outcomes", "Compute the outcomes", ["4.2", "4.3", "4.4", "4.5"],
         {"done": int(bool(runs_done) and bool(test_done)) + int(len(runs_done) >= 36), "total": 2,
          "detail": "available as soon as runs and the test sample are complete"}),
        ("Evaluation and review", "review", "Write the review from the frozen pipeline", ["5"],
         {"done": int(bool(s.get("review_written"))), "total": 1, "detail": "after the runs"}),
        ("Reporting", "deviations", "Log every deviation from the protocol", ["Appendix B"],
         {"done": len(devs), "total": 0, "detail": f"{len(devs)} logged"}),
        ("Reporting", "deposit", "Deposit data and code", ["Data availability"],
         {"done": int(bool(s.get("deposit_doi"))), "total": 1, "detail": s.get("deposit_doi") or "not deposited"}),
        ("Reporting", "submit", "Submit to Renewable and Sustainable Energy Reviews", ["—"],
         {"done": int(bool(s.get("submitted_date"))), "total": 1, "detail": s.get("submitted_date") or "not submitted"}),
    ]
    out = []
    for phase, sid, title, paper, p in steps:
        status = p.get("status") or (("ongoing" if p["done"] else "not started") if p["total"] == 0 else _st(p["done"], p["total"], p.get("started")))
        out.append({"phase": phase, "id": sid, "title": title, "paper": paper, "done": p["done"], "total": p["total"],
                    "status": status, "detail": p["detail"]})
    counted = [x for x in out if x["id"] not in ("nominate", "deviations")]  # these two are ongoing logs, not steps
    sections = {}
    for x in out:
        for sec in x["paper"]:
            sections.setdefault(sec, []).append(x)
    paper = [{"section": sec, "ready": all(x["status"] in ("done", "ongoing") for x in xs),
              "waiting_for": [x["title"] for x in xs if x["status"] not in ("done", "ongoing")]}
             for sec, xs in sections.items() if sec != "—"]
    order = ["Title page", "3.1", "3.4", "3.6", "4.1", "4.2", "4.3", "4.4", "4.5", "5", "CRediT", "Data availability", "Appendix B"]
    paper.sort(key=lambda x: order.index(x["section"]) if x["section"] in order else 99)
    return {"steps": out, "done_steps": sum(x["status"] == "done" for x in counted), "counted_steps": len(counted),
            "paper": paper, "settings": s, "queues": qp, "updated": now()}


ROUTES = [
    ("GET", r"^/api/study/plan$", plan),
    ("GET", r"^/api/study/schema$", schema),
    ("GET", r"^/api/study/settings$", get_settings),
    ("PUT", r"^/api/study/settings$", put_settings),
    ("GET", r"^/api/study/c/(?P<c>[a-z_]+)$", list_items),
    ("PUT", r"^/api/study/c/search_runs/(?P<iid>[A-Za-z0-9_-]+)/ids$", put_search_ids),
    ("PUT", r"^/api/study/c/model_runs/(?P<iid>[A-Za-z0-9_-]+)/outputs$", put_run_outputs),
    ("PUT", r"^/api/study/c/(?P<c>[a-z_]+)/(?P<iid>[A-Za-z0-9_-]+)$", put_item),
    ("GET", r"^/api/study/split$", get_split),
    ("PUT", r"^/api/study/split$", put_split),
    ("GET", r"^/api/study/locks$", list_locks),
    ("PUT", r"^/api/study/locks/(?P<name>[a-z0-9-]+)$", put_lock),
    ("GET", r"^/api/study/outcomes$", outcomes),
]
