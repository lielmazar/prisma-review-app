"""MCP server for AI raters (Streamable HTTP, JSON responses, no sessions).

Serves MCP 2026-07-28 (per-request _meta, server/discover) and, for clients that still open with an
initialize handshake, 2025-11-25 / 2025-06-18 / 2025-03-26 statelessly. Raters are authenticated
upstream (oauth.py); this module receives the rater identity and never trusts one from tool arguments.

What a rater can see: the screening manual and lists, one record at a time (title, abstract, type, venue,
year), and its own progress. Nothing about other raters, the study design or Claude's design aid.
"""
import base64
import hashlib
import hmac
import json
import os
import time

try:
    from . import manual as mman
    from . import tree as dtree
except ImportError:
    import manual as mman
    import tree as dtree

MODERN = ["2026-07-28"]
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26"]
SUPPORTED = MODERN + LEGACY
SERVER_INFO = {"name": "literature-screening", "title": "Literature screening", "version": "2.0.0"}
INSTRUCTIONS = ("Literature screening service. Before rating, call get_guidelines and read the whole screening manual. "
                "Rate one record at a time: get_next_record, decide from its title and abstract only, then submit_rating "
                "with an answer for every question on the decision path. Do not search the web or use other sources.")
ALLOWED_ORIGINS = {"https://claude.ai", "https://claude.com", "https://chatgpt.com"}
TTL = {"ttlMs": 300000, "cacheScope": "private"}


class RpcError(Exception):
    def __init__(self, code, message, http=200, data=None):
        super().__init__(message)
        self.code, self.message, self.http, self.data = code, message, http, data


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------- queue, manual and secrets ----------

def rater_queue(store):
    """The queue open to AI raters (queue.json with "ai_raters": true)."""
    for k in store.list_keys("queues/"):
        parts = k.split("/")
        if len(parts) == 3 and parts[2] == "queue.json":
            cfg = store.get_json(k)
            if cfg and cfg.get("ai_raters") and cfg.get("tree"):
                return parts[1], cfg
    raise RpcError(-32603, "no screening queue is open to raters")


def manual_for(store, q, cfg):
    rater = store.get_json(f"queues/{q}/rater.json")
    if not rater:
        raise RpcError(-32603, "the screening manual is not loaded")
    text = mman.render(cfg, rater)
    return text, mman.version(text, cfg["tree"].get("version", "2"))


def secret(store):
    s = store.get_json("config/mcp-secret.json")
    if not s:
        s = {"key": os.urandom(32).hex(), "created": now()}
        store.put_json("config/mcp-secret.json", s)
    return bytes.fromhex(s["key"])


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def assignment_id(key, q, rid, sub):
    payload = f"{q}|{rid}|{sub}".encode()
    return _b64(payload) + "." + hmac.new(key, payload, hashlib.sha256).hexdigest()[:24]


def read_assignment(key, aid, sub):
    try:
        p, sig = aid.split(".", 1)
        payload = _unb64(p)
    except (ValueError, TypeError):
        raise RpcError(0, "unknown assignment_id")
    if not hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).hexdigest()[:24], sig):
        raise RpcError(0, "unknown assignment_id")
    q, rid, owner = payload.decode().split("|", 2)
    if owner != sub:
        raise RpcError(0, "this assignment belongs to another rater")
    return q, rid


def rater_order(ids, sub):
    """A fixed random order of the records for each rater, different between raters."""
    return sorted(ids, key=lambda rid: hashlib.sha256(f"{sub}:{rid}".encode()).hexdigest())


def rated_ids(store, q, sub):
    pre = f"queues/{q}/decisions/{sub}/"
    return {k[len(pre):-5] for k in store.list_keys(pre) if k.endswith(".json")}


# ---------- tools ----------

def tool_defs(cfg):
    return [
        {"name": "get_guidelines", "title": "Get the screening manual",
         "description": "Returns the complete screening manual (eligibility questions, in-scope lists, answer format, "
                        "worked examples) and its version. Read it before rating; pass the version to submit_rating.",
         "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
         "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
        {"name": "get_next_record", "title": "Get the next record to rate",
         "description": "Returns the next record you have not rated (title, abstract, publication type, venue, year) "
                        "with an assignment_id, and your progress. Returns done=true when nothing is left.",
         "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
         "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
        {"name": "submit_rating", "title": "Submit a rating",
         "description": "Records your answers for one record. The service checks them against the decision tree, the "
                        "quotes against the title and abstract, and the list codes; on an error, correct and resubmit. "
                        "Each record can be rated once.",
         "inputSchema": mman.rating_schema(cfg),
         "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}},
        {"name": "get_progress", "title": "Get your progress",
         "description": "How many records you have rated and how many remain.",
         "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
         "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
    ]


def _progress(store, q, recs, sub):
    done = len(rated_ids(store, q, sub) & {r["id"] for r in recs})
    return {"rated": done, "remaining": len(recs) - done, "total": len(recs)}


def call_tool(store, rater, name, args, client):
    q, cfg = rater_queue(store)
    recs = store.get_json(f"queues/{q}/records.json", [])
    sub = rater["sub"]
    if name == "get_guidelines":
        text, ver = manual_for(store, q, cfg)
        return {"manual_version": ver, "manual": text}
    if name == "get_progress":
        return _progress(store, q, recs, sub)
    if name == "get_next_record":
        done = rated_ids(store, q, sub)
        byid = {r["id"]: r for r in recs}
        for rid in rater_order(list(byid), sub):
            if rid not in done:
                r = byid[rid]
                return {"done": False, "assignment_id": assignment_id(secret(store), q, rid, sub),
                        "title": r.get("title") or "", "abstract": r.get("abstract") or "(no abstract available)",
                        "publication_type": r.get("type") or "", "venue": r.get("venue") or "", "year": r.get("year"),
                        "progress": _progress(store, q, recs, sub)}
        return {"done": True, "progress": _progress(store, q, recs, sub)}
    if name == "submit_rating":
        return submit_rating(store, rater, q, cfg, recs, args, client)
    raise RpcError(-32602, f"unknown tool {name}")


def submit_rating(store, rater, q, cfg, recs, args, client):
    sub = rater["sub"]
    for k in ("assignment_id", "manual_version", "answers", "model"):
        if not args.get(k):
            raise RpcError(0, f"{k} is required")
    aq, rid = read_assignment(secret(store), str(args["assignment_id"]), sub)
    rec = next((r for r in recs if r["id"] == rid), None)
    if aq != q or rec is None:
        raise RpcError(0, "unknown assignment_id")
    key = f"queues/{q}/decisions/{sub}/{rid}.json"
    if store.get_json(key):
        raise RpcError(0, "you have already rated this record; call get_next_record")
    _, ver = manual_for(store, q, cfg)
    if args["manual_version"] != ver:
        raise RpcError(0, f"the manual has changed (now {ver}); call get_guidelines, read it, and rate again")
    answers = args["answers"]
    if not isinstance(answers, dict) or not all(isinstance(v, dict) for v in answers.values()):
        raise RpcError(0, "answers must be an object keyed by question id, each {answer, quote?, codes?}")
    record = {"title": rec.get("title"), "abstract": rec.get("abstract")}
    try:
        res, problems = mman.check_rating(cfg, record, answers)
    except dtree.TreeError as e:
        raise RpcError(0, str(e))
    if problems:
        raise RpcError(0, "; ".join(problems))
    fields = cfg.get("fields", {})
    pf = cfg.get("tree_field", "primary")
    stages = fields.get("stage", {}).get("options", [])
    flags_ok = fields.get("flags", {}).get("options", [])
    other = [s for s in (args.get("other_stages") or []) if s in stages and s != res["primary"]]
    flags = [f for f in (args.get("flags") or []) if f in flags_ok]
    kept = {k: {kk: vv for kk, vv in answers[k].items() if kk in ("answer", "quote", "codes")} for k in res["path"]}
    obj = {"decision": res["decision"], "reason": res["reason"],
           "fields": {pf: res["primary"], "stage": other if res["decision"] == "include" else [], "flags": flags},
           "path": res["path"], "answers": kept, "note": str(args.get("note") or "")[:2000],
           "reviewer": rater["label"], "sub": sub, "ai": True, "via": "mcp",
           "model": str(args["model"])[:200], "client": client, "manual_version": ver, "ts": now()}
    store.put_json(key, obj)
    store.put_json(f"audit/{q}/{obj['ts']}-{sub}-{rid}.json", {"event": "ai-rating", "record": rid, **obj})
    return {"recorded": True, "decision": res["decision"], "reason": res["reason"], "primary_stage": res["primary"],
            "progress": _progress(store, q, recs, sub)}


# ---------- resources and prompts ----------

def resources(cfg):
    out = [{"uri": "screening://manual", "name": "manual", "title": "Screening manual", "mimeType": "text/markdown",
            "description": "The complete screening manual."},
           {"uri": "screening://rating-schema", "name": "rating-schema", "title": "Rating schema",
            "mimeType": "application/schema+json", "description": "JSON Schema of submit_rating's arguments."}]
    for code, lst in (cfg.get("lists") or {}).items():
        out.append({"uri": f"screening://lists/{code}", "name": f"list-{code}", "title": f"List {code}: {lst['title']}",
                    "mimeType": "text/markdown"})
    return out


def read_resource(store, uri):
    q, cfg = rater_queue(store)
    if uri == "screening://manual":
        text, _ = manual_for(store, q, cfg)
        return [{"uri": uri, "mimeType": "text/markdown", "text": text}]
    if uri == "screening://rating-schema":
        return [{"uri": uri, "mimeType": "application/schema+json", "text": json.dumps(mman.rating_schema(cfg), indent=1)}]
    if uri.startswith("screening://lists/"):
        md = mman.lists_md(cfg).get(uri.rsplit("/", 1)[1])
        if md:
            return [{"uri": uri, "mimeType": "text/markdown", "text": md}]
    raise RpcError(-32602, f"resource not found: {uri}")


PROMPTS = [{"name": "screen_records", "title": "Screen records",
            "description": "Instructions and the full manual for a screening session.",
            "arguments": [{"name": "count", "description": "How many records to rate in this session (default 20).",
                           "required": False}]}]


def get_prompt(store, name, args):
    if name != "screen_records":
        raise RpcError(-32602, f"unknown prompt {name}")
    q, cfg = rater_queue(store)
    text, ver = manual_for(store, q, cfg)
    try:
        n = max(1, min(100, int((args or {}).get("count") or 20)))
    except ValueError:
        n = 20
    msg = (f"Rate {n} records with the literature screening tools, one at a time. For each: call get_next_record, "
           f"decide from its title and abstract only, then call submit_rating with manual_version \"{ver}\". Do not "
           "search the web, open links or use any other source. When done, report how many you rated.\n\n" + text)
    return {"description": "Screening session", "messages": [{"role": "user", "content": {"type": "text", "text": msg}}]}


# ---------- JSON-RPC over HTTP ----------

def _decode_header(v):
    if v and v.startswith("=?base64?") and v.endswith("?="):
        try:
            return base64.b64decode(v[9:-2]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
    return v


def _result(id_, res, modern):
    res = dict(res)
    res["resultType"] = "complete"
    if modern:
        res.setdefault("_meta", {})["io.modelcontextprotocol/serverInfo"] = SERVER_INFO
    return {"jsonrpc": "2.0", "id": id_, "result": res}


def _error(id_, code, message, data=None):
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": id_, "error": err}


def capabilities():
    return {"tools": {"listChanged": False}, "resources": {"listChanged": False}, "prompts": {"listChanged": False}}


def rpc(store, rater, msg, modern):
    m, params, id_ = msg.get("method"), msg.get("params") or {}, msg.get("id")
    client = (params.get("_meta") or {}).get("io.modelcontextprotocol/clientInfo")
    q, cfg = rater_queue(store)
    if m == "initialize":
        want = params.get("protocolVersion")
        return _result(id_, {"protocolVersion": want if want in LEGACY else LEGACY[0], "capabilities": capabilities(),
                             "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}, False)
    if m == "server/discover":
        return _result(id_, {"supportedVersions": SUPPORTED, "capabilities": capabilities(),
                             "instructions": INSTRUCTIONS, **TTL}, modern)
    if m == "ping":
        return _result(id_, {}, modern)
    if m == "tools/list":
        return _result(id_, {"tools": tool_defs(cfg), **TTL}, modern)
    if m == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in tool_defs(cfg)}:
            raise RpcError(-32602, f"unknown tool {name}")
        try:
            out = call_tool(store, rater, name, args, client)
        except RpcError as e:
            if e.code != 0:
                raise
            return _result(id_, {"content": [{"type": "text", "text": "Error: " + e.message}], "isError": True}, modern)
        text = out["manual"] if name == "get_guidelines" else json.dumps(out, ensure_ascii=False, indent=1)
        if name == "get_guidelines":
            text = f"Manual version: {out['manual_version']}\n\n" + text
        return _result(id_, {"content": [{"type": "text", "text": text}], "structuredContent": out}, modern)
    if m == "resources/list":
        return _result(id_, {"resources": resources(cfg), **TTL}, modern)
    if m == "resources/templates/list":
        return _result(id_, {"resourceTemplates": [], **TTL}, modern)
    if m == "resources/read":
        return _result(id_, {"contents": read_resource(store, params.get("uri") or ""), **TTL}, modern)
    if m == "prompts/list":
        return _result(id_, {"prompts": PROMPTS, **TTL}, modern)
    if m == "prompts/get":
        return _result(id_, get_prompt(store, params.get("name"), params.get("arguments")), modern)
    raise RpcError(-32601, f"method not found: {m}", http=404 if modern else 200)


def handle_http(store, rater, method, headers, body, rpc_fn=None):
    """One HTTP request to an MCP endpoint (this one, or rpc_fn's). headers: lower-case names. Returns (status, headers, body)."""
    jh = {"content-type": "application/json"}
    origin = headers.get("origin")
    if origin and origin not in ALLOWED_ORIGINS:
        return 403, jh, json.dumps(_error(None, -32600, "origin not allowed"))
    if method != "POST":
        return 405, {**jh, "allow": "POST"}, json.dumps(_error(None, -32600, "use POST"))
    try:
        msg = json.loads(body or "")
    except json.JSONDecodeError:
        return 400, jh, json.dumps(_error(None, -32700, "parse error"))
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return 400, jh, json.dumps(_error(None, -32600, "invalid request (batches are not supported)"))
    if "id" not in msg:  # notification (for example notifications/initialized)
        return 202, {}, ""
    id_, m, params = msg["id"], msg["method"], msg.get("params") or {}
    meta = params.get("_meta") or {}
    ver = meta.get("io.modelcontextprotocol/protocolVersion")
    modern = ver is not None
    if modern:
        if ver not in SUPPORTED:
            return 400, jh, json.dumps(_error(id_, -32022, "Unsupported protocol version",
                                              {"supported": SUPPORTED, "requested": ver}))
        checks = [("mcp-protocol-version", ver), ("mcp-method", m)]
        if m in ("tools/call", "prompts/get"):
            checks.append(("mcp-name", params.get("name")))
        if m == "resources/read":
            checks.append(("mcp-name", params.get("uri")))
        for h, want in checks:
            got = _decode_header(headers.get(h)) if h == "mcp-name" else headers.get(h)
            if got != want:
                return 400, jh, json.dumps(_error(id_, -32020, f"Header mismatch: {h} is {got!r}, body has {want!r}"))
    try:
        out = (rpc_fn or rpc)(store, rater, msg, modern)
        status = 200
    except RpcError as e:
        out, status = _error(id_, e.code if e.code else -32603, e.message, e.data), e.http
    rh = dict(jh)
    rh["mcp-protocol-version"] = ver or headers.get("mcp-protocol-version") or (
        out.get("result", {}).get("protocolVersion") if m == "initialize" else LEGACY[0])
    return status, rh, json.dumps(out, ensure_ascii=False)
