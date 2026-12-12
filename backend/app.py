"""API for human screening decisions. Runs as one Lambda behind an HTTP API (Cognito JWT)
or locally through dev_server.py.

Blinding rules, enforced here rather than in the browser:
- a reviewer only ever receives a record's bibliographic fields and their own decision;
- every signed-in person is a researcher: they screen, reconcile, see agreement and export;
- a record is screened by the first `reviewers_required` researchers who decide it (two by default);
  once it has them it is no longer offered to anyone else, and a further decision is refused;
- other people's decisions, including those of AI raters such as Claude, are shown only for records that
  already have all the required human decisions, so nobody sees them while they could still screen it.
"""
import base64
import csv
import io
import os
import json
import re
import time
from collections import defaultdict

try:
    from . import auto, mcp, oauth, protocol, research_mcp, stats, study, tree as dtree
    from .store import from_env
except ImportError:  # Lambda: files sit at the package root
    import auto
    import mcp
    import oauth
    import protocol
    import research_mcp
    import stats
    import study
    import tree as dtree
    from store import from_env

RESEARCHERS = "researchers"  # the one Cognito group for people; AI raters are in ai-raters
RID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
QID = re.compile(r"^[a-z0-9-]{1,60}$")
BLIND_FIELDS = ("id", "title", "abstract", "doi", "url", "year", "venue", "type", "authors")
AI_PREFIX = "ai-"  # AI raters (accounts in the ai-raters group, rating through /mcp) store decisions like
                   # humans but never count towards reviewers_required, which counts human reviewers only


def humans(d):
    return {s: v for s, v in d.items() if not s.startswith(AI_PREFIX)}


class HttpError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------- queue helpers ----------

def load_queue(store, q):
    if not QID.match(q):
        raise HttpError(404, "no such queue")
    cfg = store.get_json(f"queues/{q}/queue.json")
    if cfg is None:
        raise HttpError(404, "no such queue")
    recs = store.get_json(f"queues/{q}/records.json", [])
    return cfg, recs


def my_decided_ids(store, q, sub):
    pre = f"queues/{q}/decisions/{sub}/"
    return {k[len(pre):-5] for k in store.list_keys(pre) if k.endswith(".json")}


def all_decisions(store, q):
    """{rid: {sub: decision}} for every stored decision."""
    pre = f"queues/{q}/decisions/"
    keys = [k for k in store.list_keys(pre) if k.endswith(".json")]
    out = defaultdict(dict)
    for k, v in store.get_many(keys).items():
        if v:
            sub, rid = k[len(pre):-5].split("/", 1)
            out[rid][sub] = v
    return out


def all_finals(store, q):
    pre = f"queues/{q}/final/"
    keys = [k for k in store.list_keys(pre) if k.endswith(".json")]
    return {k[len(pre):-5]: v for k, v in store.get_many(keys).items() if v}


def blind(rec):
    return {k: rec.get(k) for k in BLIND_FIELDS if rec.get(k) not in (None, "")}


def validate_decision(cfg, body):
    """Check a decision against the queue's options and fields, and against its decision tree
    when the rater answered it: the tree's outcome must match the decision and primary stage."""
    dec = body.get("decision")
    if dec not in [o["value"] for o in cfg["options"]]:
        raise HttpError(400, "decision must be one of the queue's options")
    if cfg.get("kind") == "extraction":
        return (dec, validate_extraction(cfg, dec, body.get("fields") or {}), str(body.get("note") or "")[:2000], None)
    fields = {}
    for name, spec in cfg.get("fields", {}).items():
        val = (body.get("fields") or {}).get(name)
        if spec["type"] == "multi":
            val = [v for v in (val or []) if v in spec["options"]]
            if spec.get("required_when") == dec and not val:
                raise HttpError(400, f"{spec['label']} is required for '{dec}'")
        elif spec["type"] == "single":
            val = val if val in spec["options"] else None
            if spec.get("required_when") == dec and not val:
                raise HttpError(400, f"{spec['label']} is required for '{dec}'")
        fields[name] = val
    path = None
    if body.get("path") and cfg.get("tree"):
        try:
            res = dtree.evaluate(cfg["tree"], body["path"])
        except dtree.TreeError as e:
            raise HttpError(400, str(e))
        if res["decision"] != dec:
            raise HttpError(400, f"the decision tree gives '{res['decision']}', not '{dec}'")
        pf = cfg.get("tree_field", "primary")
        if res["primary"] and fields.get(pf) != res["primary"]:
            raise HttpError(400, f"the decision tree gives primary stage {res['primary']}")
        path = res["path"]
    note = str(body.get("note") or "")[:2000]
    return dec, fields, note, path


def validate_extraction(cfg, dec, raw):
    """Extraction queues: each field is {value, quote}; required fields need a value when the study is extracted."""
    out = {}
    for f in cfg.get("extract_fields", []):
        v = raw.get(f["name"]) or {}
        if not isinstance(v, dict):
            v = {"value": v}
        val, quote = str(v.get("value") or "").strip()[:2000], str(v.get("quote") or "").strip()[:2000]
        if f.get("type") == "single" and val and val not in f.get("options", []):
            raise HttpError(400, f"{f['label']}: not one of the allowed values")
        if dec == "extracted" and f.get("required") and not val:
            raise HttpError(400, f"{f['label']} is required")
        out[f["name"]] = {"value": val or None, "quote": quote or None}
    return out


def refuse_if_locked(store, q):
    if study.is_locked(store, q):
        raise HttpError(409, "this queue is part of the locked reference set; no further changes")


# ---------- endpoints ----------

def me(store, user, **_):
    return user


def list_queues(store, user, **_):
    out = []
    for k in store.list_keys("queues/"):
        parts = k.split("/")
        if len(parts) == 3 and parts[2] == "queue.json":
            q = parts[1]
            cfg, recs = load_queue(store, q)
            mine = my_decided_ids(store, q, user["sub"])
            ids = {r["id"] for r in recs}
            need, counts = cfg.get("reviewers_required", 2), human_counts(store, q)
            out.append({"id": q, "title": cfg["title"], "description": cfg.get("description", ""),
                        "kind": cfg.get("kind", "screening"), "order_key": cfg.get("order_key", 99),
                        "total": len(recs), "mine_done": len(mine & ids), "reviewers_required": need,
                        "complete": sum(1 for i in ids if counts.get(i, 0) >= need),
                        "open_to_me": sum(1 for i in ids if i not in mine and counts.get(i, 0) < need),
                        "locked": study.is_locked(store, q)})
    out.sort(key=lambda x: (x["order_key"], x["id"]))
    return out


def get_queue(store, user, q, **_):
    cfg, recs = load_queue(store, q)
    mine = my_decided_ids(store, q, user["sub"])
    return {**cfg, "id": q, "total": len(recs), "mine_done": len(mine & {r["id"] for r in recs}),
            "order": [r["id"] for r in recs], "mine": sorted(mine), "locked": study.is_locked(store, q),
            "guide": store.get_json(f"queues/{q}/guide.json")}


def next_record(store, user, q, query, **_):
    cfg, recs = load_queue(store, q)
    mine = my_decided_ids(store, q, user["sub"])
    after = query.get("after")
    ids = [r["id"] for r in recs]
    start = ids.index(after) + 1 if after in ids else 0
    need = cfg.get("reviewers_required", 2)
    counts = human_counts(store, q)
    for r in recs[start:] + recs[:start]:
        if r["id"] not in mine and counts.get(r["id"], 0) < need:
            return {"record": blind(r)}
    return {"record": None}


def get_record(store, user, q, rid, **_):
    cfg, recs = load_queue(store, q)
    rec = next((r for r in recs if r["id"] == rid), None)
    if rec is None:
        raise HttpError(404, "no such record")
    mine = store.get_json(f"queues/{q}/decisions/{user['sub']}/{rid}.json")
    locked = store.get_json(f"queues/{q}/final/{rid}.json") is not None
    return {"record": blind(rec), "mine": mine, "locked": locked}


def put_decision(store, user, q, rid, body, **_):
    require_researcher(user)
    cfg, recs = load_queue(store, q)
    if not any(r["id"] == rid for r in recs):
        raise HttpError(404, "no such record")
    mine_before = store.get_json(f"queues/{q}/decisions/{user['sub']}/{rid}.json") is not None
    if not mine_before and human_counts(store, q).get(rid, 0) >= cfg.get("reviewers_required", 2):
        raise HttpError(409, "this record already has its screeners")
    if store.get_json(f"queues/{q}/final/{rid}.json") is not None:
        raise HttpError(409, "this record is already reconciled")
    refuse_if_locked(store, q)
    dec, fields, note, path = validate_decision(cfg, body)
    obj = {"decision": dec, "fields": fields, "note": note, "path": path, "reviewer": user["email"],
           "sub": user["sub"], "ts": now()}
    store.put_json(f"queues/{q}/decisions/{user['sub']}/{rid}.json", obj)
    store.put_json(f"audit/{q}/{obj['ts']}-{user['sub']}-{rid}.json", {"event": "decision", "record": rid, **obj})
    return obj


def require_researcher(user):
    if not user.get("researcher"):
        raise HttpError(403, "researchers only")


def human_counts(store, q):
    """How many people (not AI raters) have decided each record, from the key names alone (no reads)."""
    out = defaultdict(int)
    pre = f"queues/{q}/decisions/"
    for k in store.list_keys(pre):
        parts = k[len(pre):].split("/")
        if len(parts) == 2 and parts[1].endswith(".json") and not parts[0].startswith(AI_PREFIX):
            out[parts[1][:-5]] += 1
    return out


def reconcile(store, user, q, query, **_):
    require_researcher(user)
    cfg, recs = load_queue(store, q)
    need = cfg.get("reviewers_required", 2)
    decs, finals = all_decisions(store, q), all_finals(store, q)
    want = query.get("filter", "disagree")
    out = []
    for r in recs:
        d = decs.get(r["id"], {})
        if len(humans(d)) < need:
            continue  # not complete: someone could still screen it, so keep everyone blind
        hd = humans(d)
        labels = {v["decision"] for v in hd.values()}
        stages = {json.dumps(v.get("fields") or {}, sort_keys=True) for v in hd.values()}
        agree = len(labels) == 1
        status = "final" if r["id"] in finals else ("agree" if agree else "disagree")
        if want == "disagree" and status != "disagree":
            continue
        if want == "open" and status == "final":
            continue
        ordered = sorted(d.values(), key=lambda v: (v.get("sub", "").startswith(AI_PREFIX), v["reviewer"]))
        ai_disagrees = any(v["decision"] not in labels for s, v in d.items() if s.startswith(AI_PREFIX))
        out.append({"record": blind(r), "decisions": ordered, "final": finals.get(r["id"]), "status": status,
                    "fields_differ": len(stages) > 1, "ai_disagrees": ai_disagrees})
    pending = sum(1 for r in recs if len(humans(decs.get(r["id"], {}))) < need)
    return {"items": out, "pending_records": pending, "reviewers_required": need}


def put_final(store, user, q, rid, body, **_):
    require_researcher(user)
    cfg, recs = load_queue(store, q)
    if not any(r["id"] == rid for r in recs):
        raise HttpError(404, "no such record")
    d = all_decisions(store, q).get(rid, {})
    if len(humans(d)) < cfg.get("reviewers_required", 2):
        raise HttpError(409, "not all human reviewers have decided this record")
    refuse_if_locked(store, q)
    dec, fields, note, _ = validate_decision(cfg, body)
    obj = {"decision": dec, "fields": fields, "note": note, "by": user["email"], "ts": now(),
           "basis": {v["reviewer"]: v["decision"] for v in d.values()}}
    store.put_json(f"queues/{q}/final/{rid}.json", obj)
    store.put_json(f"audit/{q}/{obj['ts']}-{user['sub']}-{rid}-final.json", {"event": "final", "record": rid, **obj})
    return obj


def queue_stats(store, user, q, **_):
    require_researcher(user)
    cfg, recs = load_queue(store, q)
    ids = [r["id"] for r in recs]
    decs, finals = all_decisions(store, q), all_finals(store, q)
    reviewers = {}
    for rid in ids:
        for sub, v in decs.get(rid, {}).items():
            reviewers.setdefault(sub, v["reviewer"])
    per = {reviewers[s]: sum(1 for rid in ids if s in decs.get(rid, {})) for s in reviewers}
    subs = sorted(reviewers)
    pairs = []
    for i in range(len(subs)):
        for j in range(i + 1, len(subs)):
            a, b = subs[i], subs[j]
            common = [rid for rid in ids if a in decs.get(rid, {}) and b in decs.get(rid, {})]
            res = stats.cohen([decs[r][a]["decision"] for r in common], [decs[r][b]["decision"] for r in common])
            if res:
                pairs.append({"a": reviewers[a], "b": reviewers[b],
                              "involves_ai": a.startswith(AI_PREFIX) or b.startswith(AI_PREFIX), **res})
    tree = cfg.get("tree") or {}
    nodes = [n["id"] for n in dtree.questions(tree)] if tree else []
    pf = cfg.get("tree_field", "primary")
    by_question = []
    for i in range(len(subs)):
        for j in range(i + 1, len(subs)):
            a, b = subs[i], subs[j]
            both = [rid for rid in ids if a in decs.get(rid, {}) and b in decs.get(rid, {})]
            for nid in nodes:
                pairs_ = [((decs[r][a].get("path") or {}).get(nid), (decs[r][b].get("path") or {}).get(nid)) for r in both]
                pairs_ = [(x, y) for x, y in pairs_ if x and y]
                res = stats.cohen([x for x, _ in pairs_], [y for _, y in pairs_])
                if res:
                    by_question.append({"question": nid, "a": reviewers[a], "b": reviewers[b], **res})
            prim = [((decs[r][a].get("fields") or {}).get(pf), (decs[r][b].get("fields") or {}).get(pf)) for r in both]
            prim = [(x, y) for x, y in prim if x and y]
            res = stats.cohen([x for x, _ in prim], [y for _, y in prim])
            if res:
                by_question.append({"question": "primary stage", "a": reviewers[a], "b": reviewers[b], **res})

    def fleiss_over(group):
        full = [rid for rid in ids if group and all(s in decs.get(rid, {}) for s in group)]
        return stats.fleiss([[decs[r][s]["decision"] for s in group] for r in full]) if len(group) >= 2 else None
    human_subs = [s for s in subs if not s.startswith(AI_PREFIX)]
    fin = {}
    for v in finals.values():
        fin[v["decision"]] = fin.get(v["decision"], 0) + 1
    return {"records": len(ids), "decisions_per_reviewer": per, "pairwise_cohen": pairs,
            "fleiss_humans": fleiss_over(human_subs), "fleiss_all_raters": fleiss_over(subs),
            "ai_raters": [reviewers[s] for s in subs if s.startswith(AI_PREFIX)], "by_question": by_question,
            "questions": {n["id"]: n["q"] for n in dtree.questions(tree)} if tree else {},
            "final_counts": fin,
            "finalised": len(finals)}


def fmt(v):
    if isinstance(v, dict):  # extraction field
        return v.get("value") or ""
    return ";".join(v) if isinstance(v, list) else (v or "")


def fmt_path(p):
    return " ".join(f"{k}={v}" for k, v in (p or {}).items())


def export_csv(store, user, q, **_):
    require_researcher(user)
    cfg, recs = load_queue(store, q)
    decs, finals = all_decisions(store, q), all_finals(store, q)
    reviewers = sorted({v["reviewer"] for d in decs.values() for v in d.values()})
    fnames = list(cfg.get("fields", {}))
    buf = io.StringIO()
    w = csv.writer(buf)
    head = ["id", "title", "doi", "year"]
    for rv in reviewers:
        head += [f"{rv}:decision"] + [f"{rv}:{f}" for f in fnames] + [f"{rv}:path", f"{rv}:note"]
    head += ["final_decision"] + [f"final_{f}" for f in fnames] + ["final_note", "final_by"]
    w.writerow(head)
    for r in recs:
        row = [r["id"], r.get("title", ""), r.get("doi", ""), r.get("year", "")]
        by_rev = {v["reviewer"]: v for v in decs.get(r["id"], {}).values()}
        for rv in reviewers:
            v = by_rev.get(rv) or {}
            row += [v.get("decision", "")] + [fmt(v.get("fields", {}).get(f)) for f in fnames] + [fmt_path(v.get("path")), v.get("note", "")]
        fv = finals.get(r["id"]) or {}
        row += [fv.get("decision", "")] + [fmt(fv.get("fields", {}).get(f)) for f in fnames] + [fv.get("note", ""), fv.get("by", "")]
        w.writerow(row)
    return buf.getvalue()


ROUTES = [
    ("GET", r"^/api/me$", me),
    ("GET", r"^/api/queues$", list_queues),
    ("GET", r"^/api/queues/(?P<q>[^/]+)$", get_queue),
    ("GET", r"^/api/queues/(?P<q>[^/]+)/next$", next_record),
    ("GET", r"^/api/queues/(?P<q>[^/]+)/records/(?P<rid>[^/]+)$", get_record),
    ("PUT", r"^/api/queues/(?P<q>[^/]+)/records/(?P<rid>[^/]+)/decision$", put_decision),
    ("GET", r"^/api/queues/(?P<q>[^/]+)/reconcile$", reconcile),
    ("PUT", r"^/api/queues/(?P<q>[^/]+)/records/(?P<rid>[^/]+)/final$", put_final),
    ("GET", r"^/api/queues/(?P<q>[^/]+)/stats$", queue_stats),
    ("GET", r"^/api/queues/(?P<q>[^/]+)/export$", export_csv),
]


RUNNER = None


def runner():
    global RUNNER
    RUNNER = RUNNER or auto.CodeBuildRunner()
    return RUNNER


def auto_state(store, user, **_):
    return auto.state(store)


def auto_run(store, user, key, **_):
    return auto.run_now(store, runner(), user, key)


def list_files(store, user, query, **_):
    """Files the automatic runs wrote (hash files, exports, the deposit bundle), with download links valid 1 hour."""
    item = query.get("item", "")
    if item and not re.match(r"^[a-z-]{1,40}$", item):
        raise HttpError(400, "bad item")
    pre = f"study/artifacts/{item + '/' if item else ''}"
    keys = sorted((k for k in store.list_keys(pre) if not k.endswith("/")), reverse=True)[:200]
    url = getattr(store, "presign", None)
    return [{"key": k, "name": k[len("study/artifacts/"):], "url": url(k) if url else None} for k in keys]


EXTRA_ROUTES = [
    ("GET", r"^/api/auto$", auto_state),
    ("PUT", r"^/api/auto/(?P<key>[A-Za-z0-9_.-]{1,120})/run$", auto_run),
    ("GET", r"^/api/files$", list_files),
]


def dispatch(store, user, method, path, query, body):
    for m, pat, fn in ROUTES + study.ROUTES + protocol.ROUTES + EXTRA_ROUTES:
        mt = re.match(pat, path)
        if mt and m == method:
            kw = mt.groupdict()
            if "rid" in kw and not RID.match(kw["rid"]):
                raise HttpError(404, "no such record")
            try:
                return fn(store, user, query=query or {}, body=body or {}, **kw)
            except study.StudyError as e:
                raise HttpError(e.status, e.msg)
    raise HttpError(404, "not found")


def user_from_claims(c):
    groups = c.get("cognito:groups") or []
    if isinstance(groups, str):  # HTTP API passes arrays as "[a b]"
        groups = groups.strip("[]").replace(",", " ").split()
    if "ai-raters" in groups:  # AI rater accounts use /mcp only, never the researchers' API
        raise HttpError(403, "this account rates through the MCP server")
    if RESEARCHERS not in groups:
        raise HttpError(403, "this account is not a researcher of this study")
    return {"sub": c["sub"], "email": c.get("email", c["sub"]), "researcher": True}


_store = None


def _body_text(event):
    b = event.get("body") or ""
    if event.get("isBase64Encoded"):
        b = base64.b64decode(b).decode("utf-8")
    return b


def _http(status, headers, body):
    return {"statusCode": status, "headers": headers, "body": body}


def mcp_and_oauth(event):
    """Routes outside the Cognito authorizer: the MCP endpoint and the OAuth front for connectors."""
    path, method = event["rawPath"], event["requestContext"]["http"]["method"]
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    base = os.environ.get("PUBLIC_BASE") or "https://" + event["requestContext"]["domainName"]
    body = _body_text(event)
    if path in ("/mcp", "/mcp/research"):
        research = path == "/mcp/research"
        authz = headers.get("authorization", "")
        if not authz.lower().startswith("bearer "):
            return _http(401, {"www-authenticate": oauth.www_authenticate(base, path), "content-type": "application/json"},
                         json.dumps({"error": "unauthorized"}))
        try:
            claims = oauth.verify(authz[7:].strip(), group=oauth.RESEARCHER_GROUP if research else oauth.RATER_GROUP)
            who = oauth.researcher_from_claims(claims) if research else oauth.rater_from_claims(claims)
        except oauth.AuthError as e:
            h = {"content-type": "application/json"}
            if e.status == 401:
                h["www-authenticate"] = oauth.www_authenticate(base, path) + f', error="{e.error}"'
            return _http(e.status, h, json.dumps({"error": e.error, "error_description": e.desc}))
        if research:
            return _http(*research_mcp.handle_http(_store, who, method, headers, body))
        return _http(*mcp.handle_http(_store, who, method, headers, body))
    return _http(*oauth.handle_http(mcp.secret(_store), base, method, path,
                                    event.get("queryStringParameters") or {}, headers, body))


def handler(event, context):
    global _store
    _store = _store or from_env()
    if event.get("auto") or event.get("source") == "aws.codebuild":  # the schedule, or a pipeline build that ended
        return auto.tick(_store, runner())
    p = event.get("rawPath", "")
    if p in ("/mcp", "/mcp/research") or p.startswith("/oauth/") or p.startswith("/.well-known/"):
        return mcp_and_oauth(event)
    try:
        claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
        user = user_from_claims(claims)
        body = json.loads(event.get("body") or "{}") if event.get("body") else {}
        res = dispatch(_store, user, event["requestContext"]["http"]["method"], event["rawPath"],
                       event.get("queryStringParameters"), body)
        if isinstance(res, str):
            return {"statusCode": 200, "headers": {"content-type": "text/csv; charset=utf-8"}, "body": res}
        return {"statusCode": 200, "headers": {"content-type": "application/json"}, "body": json.dumps(res)}
    except HttpError as e:
        return {"statusCode": e.status, "headers": {"content-type": "application/json"}, "body": json.dumps({"error": e.msg})}
    except (KeyError, json.JSONDecodeError):
        return {"statusCode": 400, "headers": {"content-type": "application/json"}, "body": json.dumps({"error": "bad request"})}
