"""The research protocol, kept in the app as versioned Markdown.

Researchers edit it on the Protocol page or through the researchers' MCP endpoint (/mcp/research, research_mcp.py),
for example from Claude. Every save is a new numbered version with its author, a note on what changed, and the
SHA-256 of the text; no version is ever overwritten. A save names the version it was made from, so two people
editing at once cannot silently overwrite each other: the second save is refused and must start again from the
newest version.

Once the human reference set is locked, the protocol is the one the study promised to follow: a change after that
must also say why and what it may do to the results, and it is entered in Deviations from the protocol
(Appendix B of the paper) at the same time.

Keys:
  study/protocol/current.json            the newest version (text and metadata)
  study/protocol/versions/<00001>.json   every version, in full
"""
import hashlib

try:
    from . import study
except ImportError:
    import study

MAX_BYTES = 500_000


def _vkey(n):
    return f"study/protocol/versions/{int(n):05d}.json"


def current(store, user=None, **_):
    return store.get_json("study/protocol/current.json") or {"version": 0, "markdown": "", "sha256": None,
                                                              "saved": None, "by": None, "note": ""}


def versions(store, user=None, **_):
    keys = sorted(k for k in store.list_keys("study/protocol/versions/") if k.endswith(".json"))
    out = [v for v in store.get_many(keys).values() if v]
    out.sort(key=lambda v: v["version"], reverse=True)
    return [{k: v.get(k) for k in ("version", "sha256", "saved", "by", "note", "via", "deviation", "chars")} for v in out]


def get_version(store, user=None, n=None, **_):
    v = store.get_json(_vkey(n)) if str(n or "").isdigit() else None
    if not v:
        raise study.StudyError(404, "no such protocol version")
    return v


def apply_edits(text, edits):
    """Replace each old_text, which must occur exactly once in the text as it stands when that edit is applied."""
    for i, e in enumerate(edits or []):
        old, new = (e or {}).get("old_text"), (e or {}).get("new_text", "")
        if not isinstance(old, str) or not old:
            raise study.StudyError(400, f"edit {i + 1}: give the old_text to replace")
        if not isinstance(new, str):
            raise study.StudyError(400, f"edit {i + 1}: new_text must be text")
        n = text.count(old)
        if n != 1:
            raise study.StudyError(409, f"edit {i + 1}: old_text occurs {n} times; quote enough of the text to make it unique"
                                   if n else f"edit {i + 1}: old_text not found in version as it stands")
        text = text.replace(old, new)
    return text


def update(store, user, body, via="app", **_):
    """Save a new version. body: base_version, then either markdown (the whole text) or edits, and a note.
    After the reference lock, also reason and effect (they go to Deviations from the protocol)."""
    study._need(user)
    body = body or {}
    cur = current(store)
    try:
        base = int(body.get("base_version"))
    except (TypeError, ValueError):
        raise study.StudyError(400, "give base_version: the version your change starts from")
    if base != cur["version"]:
        raise study.StudyError(409, f"the protocol has changed since version {base}: the newest is version {cur['version']} "
                                    f"(saved {cur['saved']} by {cur['by']}); read it and make your change again")
    note = str(body.get("note") or "").strip()
    if not note:
        raise study.StudyError(400, "say in a note what you changed")
    if body.get("markdown") is not None and body.get("edits"):
        raise study.StudyError(400, "give either markdown (the whole text) or edits, not both")
    if body.get("markdown") is not None:
        text = body["markdown"]
        if not isinstance(text, str):
            raise study.StudyError(400, "markdown must be text")
    elif body.get("edits"):
        text = apply_edits(cur["markdown"], body["edits"])
    else:
        raise study.StudyError(400, "give markdown (the whole text) or edits")
    text = text.replace("\r\n", "\n")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise study.StudyError(413, "the protocol is limited to 500 KB of text")
    if text == cur["markdown"]:
        raise study.StudyError(400, "nothing changed")
    locked = any(l and l.get("name") == "reference" for l in study.list_locks(store, None))
    deviation = None
    if locked and cur["version"]:
        reason, effect = str(body.get("reason") or "").strip(), str(body.get("effect") or "").strip()
        if not reason or not effect:
            raise study.StudyError(400, "the reference set is locked, so this is a deviation from the protocol: "
                                        "also say why (reason) and what it may do to the results (effect)")
        dev = study.put_item(store, user, "deviations", "new", {
            "date": study.now()[:10], "change": note, "reason": reason, "effect": effect,
            "record": f"protocol version {cur['version'] + 1}"})
        deviation = dev["id"]
    v = {"version": cur["version"] + 1, "markdown": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
         "saved": study.now(), "by": user["email"], "note": note[:1000], "via": via, "base_version": base,
         "deviation": deviation, "chars": len(text)}
    store.put_json(_vkey(v["version"]), v)
    store.put_json("study/protocol/current.json", v)
    study._audit(store, user, f"protocol-v{v['version']}", {k: v[k] for k in v if k != "markdown"})
    return {k: v[k] for k in v if k != "markdown"}


ROUTES = [
    ("GET", r"^/api/protocol$", current),
    ("PUT", r"^/api/protocol$", update),
    ("GET", r"^/api/protocol/versions$", versions),
    ("GET", r"^/api/protocol/versions/(?P<n>\d+)$", get_version),
]
