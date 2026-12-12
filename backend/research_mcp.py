"""MCP server for the researchers (POST /mcp/research): read and edit the protocol, see where the study stands.

Same transport as the AI raters' server (mcp.py: Streamable HTTP, JSON responses, no sessions) and the same OAuth
front (oauth.py), but a different audience: tokens of accounts in the researchers group only. AI rater accounts
cannot reach it, and it offers nothing about records or anyone's decisions, so it cannot unblind a rater or a
screener. Researchers add it as a connector in their chat app (Claude: Settings, Connectors, Add custom connector).
"""
import json

try:
    from . import mcp, protocol, study
except ImportError:
    import mcp
    import protocol
    import study

SERVER_INFO = {"name": "prisma-research", "title": "PRISMA review: protocol and progress", "version": "1.0.0"}
INSTRUCTIONS = ("The research protocol of an LLM-guided PRISMA review on OpenAlex (machine learning in sustainable "
                "hydrocarbon fuels). Read the protocol with get_protocol before you change it. For a small change use "
                "update_protocol with edits (each old_text must occur exactly once); send the whole markdown only for a "
                "rewrite the researcher asked for. Every save needs base_version (the version you read) and a note saying "
                "what changed; if the save is refused because the protocol changed, read it again and redo the change. "
                "After the reference set is locked, a change is a deviation: give reason and effect too. Change only what "
                "the researcher asked for. get_progress shows the work plan: what is done and what waits.")

EDIT_SCHEMA = {"type": "object", "properties": {
    "old_text": {"type": "string", "description": "Exact text to replace; must occur exactly once."},
    "new_text": {"type": "string", "description": "Replacement text; empty deletes old_text."}},
    "required": ["old_text", "new_text"]}

TOOLS = [
    {"name": "get_protocol", "title": "Read the protocol",
     "description": "The newest version of the research protocol, as Markdown, with its version number.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
    {"name": "list_protocol_versions", "title": "List protocol versions",
     "description": "Every saved version, newest first: number, date, author, note, and the deviation it was logged as, if any.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
    {"name": "get_protocol_version", "title": "Read an older protocol version",
     "description": "One saved version of the protocol, in full.",
     "inputSchema": {"type": "object", "properties": {"version": {"type": "integer", "minimum": 1}}, "required": ["version"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "update_protocol", "title": "Save a new protocol version",
     "description": ("Save a change to the protocol as a new version. Give base_version (the version you read), a note, "
                     "and either edits (preferred, for targeted changes) or markdown (the whole new text). Refused if the "
                     "protocol changed since base_version. After the reference set is locked, also give reason and effect: "
                     "the change is then logged in Deviations from the protocol."),
     "inputSchema": {"type": "object", "properties": {
         "base_version": {"type": "integer", "description": "The version number your change starts from."},
         "edits": {"type": "array", "items": EDIT_SCHEMA, "description": "Replacements, applied in order."},
         "markdown": {"type": "string", "description": "The whole new text, instead of edits."},
         "note": {"type": "string", "description": "What changed, in a sentence."},
         "reason": {"type": "string", "description": "After the lock only: why the change is needed."},
         "effect": {"type": "string", "description": "After the lock only: what it may do to the results."}},
         "required": ["base_version", "note"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False}},
    {"name": "get_progress", "title": "See the work plan's progress",
     "description": "Each work item of the plan: who does it (human, script, AI), its status, what it waits for, and the AI cost so far.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
]
TTL = mcp.TTL


def call_tool(store, user, name, args):
    if name == "get_protocol":
        return protocol.current(store)
    if name == "list_protocol_versions":
        return {"versions": protocol.versions(store)}
    if name == "get_protocol_version":
        return protocol.get_version(store, user, args.get("version"))
    if name == "update_protocol":
        return protocol.update(store, user, args, via="mcp")
    if name == "get_progress":
        p = study.plan(store, user)
        by = {x["id"]: x["title"] for x in p["steps"]}
        return {"done": p["done_steps"], "of": p["counted_steps"], "spent_usd": p["spent_usd"], "cost_cap_usd": p["cost_cap_usd"],
                "items": [{"id": x["id"], "phase": x["phase"], "title": x["title"], "who": x["actors"], "status": x["status"],
                           "detail": x["detail"], "waits_for": [by[a] for a in x["after"]]} for x in p["steps"]]}
    raise mcp.RpcError(-32602, f"unknown tool {name}")


def rpc(store, user, msg, modern):
    m, params, id_ = msg.get("method"), msg.get("params") or {}, msg.get("id")
    caps = {"tools": {"listChanged": False}}
    if m == "initialize":
        want = params.get("protocolVersion")
        return mcp._result(id_, {"protocolVersion": want if want in mcp.LEGACY else mcp.LEGACY[0], "capabilities": caps,
                                 "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}, False)
    if m == "server/discover":
        return mcp._result(id_, {"supportedVersions": mcp.SUPPORTED, "capabilities": caps, "instructions": INSTRUCTIONS, **TTL}, modern)
    if m == "ping":
        return mcp._result(id_, {}, modern)
    if m == "tools/list":
        return mcp._result(id_, {"tools": TOOLS, **TTL}, modern)
    if m == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            raise mcp.RpcError(-32602, f"unknown tool {name}")
        try:
            out = call_tool(store, user, name, args)
        except study.StudyError as e:
            return mcp._result(id_, {"content": [{"type": "text", "text": "Error: " + e.msg}], "isError": True}, modern)
        if name in ("get_protocol", "get_protocol_version"):
            text = (f"Protocol version {out['version']} (saved {out.get('saved')} by {out.get('by')}; SHA-256 {str(out.get('sha256'))[:12]}…)\n\n"
                    + (out.get("markdown") or "(empty: no protocol saved yet)"))
        else:
            text = json.dumps(out, ensure_ascii=False, indent=1)
        return mcp._result(id_, {"content": [{"type": "text", "text": text}], "structuredContent": out}, modern)
    if m in ("resources/list", "prompts/list"):
        return mcp._result(id_, {m.split("/")[0]: [], **TTL}, modern)
    raise mcp.RpcError(-32601, f"method not found: {m}", http=404 if modern else 200)


def handle_http(store, user, method, headers, body):
    return mcp.handle_http(store, user, method, headers, body, rpc_fn=rpc)
