"""Record an AI rater's decisions (by default Claude's draft screen) as reviewer decisions.

  python scripts/load_ai_decisions.py <path>/queues/domain-reviews            # deployed stack
  python scripts/load_ai_decisions.py <path>/queues/domain-reviews --local data

Reads the `draft` of every record in records.json and writes one decision object per record to
queues/<q>/decisions/ai-<name>/<record>.json, plus an audit event. AI raters are blind to nothing
(their decisions were made before screening) but humans are blind to them: the API shows them only
at reconciliation, and they never count towards reviewers_required. Existing AI decisions are kept
unless --force is given.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from backend import tree as dtree  # noqa: E402
from backend.store import LocalStore, S3Store  # noqa: E402
from load_queue import bucket_from_stack  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="queue folder with records.json; its name is the queue id")
    ap.add_argument("--name", default="claude", help="AI rater id; stored as ai-<name>")
    ap.add_argument("--label", default="Claude (AI rater)")
    ap.add_argument("--field", default="stage", help="queue field that the draft's 'stage' fills")
    ap.add_argument("--local")
    ap.add_argument("--stack", default="PrismaReviewApp")
    ap.add_argument("--bucket")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    qid = os.path.basename(os.path.normpath(a.folder))
    recs = json.load(open(os.path.join(a.folder, "records.json"), encoding="utf-8"))
    store = LocalStore(a.local) if a.local else S3Store(a.bucket or bucket_from_stack(a.stack))
    cfg = store.get_json(f"queues/{qid}/queue.json")
    if cfg is None:
        sys.exit(f"no queue '{qid}'")
    options = {o["value"] for o in cfg["options"]}
    allowed = set(cfg.get("fields", {}).get(a.field, {}).get("options", []))
    sub = "ai-" + a.name
    have = {k.rsplit("/", 1)[1][:-5] for k in store.list_keys(f"queues/{qid}/decisions/{sub}/")}
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    written = skipped = 0
    for r in recs:
        dr = r.get("draft")
        if not dr or dr.get("decision") not in options:
            continue
        if r["id"] in have and not a.force:
            skipped += 1
            continue
        stages = [s for s in (dr.get("stage") or "").split(";") if s in allowed]
        fields = {a.field: stages}
        if "primary" in cfg.get("fields", {}):
            fields["primary"] = dr.get("primary") if dr.get("primary") in cfg["fields"]["primary"]["options"] else None
        path = dr.get("path")
        if path and cfg.get("tree"):
            res = dtree.evaluate(cfg["tree"], path)  # raises if the draft's path is not a valid route
            if res["decision"] != dr["decision"] or res["primary"] != fields.get("primary"):
                sys.exit(f"{r['id']}: draft path gives {res['decision']}/{res['primary']}, draft says "
                         f"{dr['decision']}/{fields.get('primary')}")
            path = res["path"]
        obj = {"decision": dr["decision"], "fields": fields, "note": dr.get("note", ""), "path": path,
               "reviewer": a.label, "sub": sub, "ai": True, "source": dr.get("source", ""), "ts": ts}
        store.put_json(f"queues/{qid}/decisions/{sub}/{r['id']}.json", obj)
        store.put_json(f"audit/{qid}/{ts}-{sub}-{r['id']}.json", {"event": "ai_decision", "record": r["id"], **obj})
        written += 1
    print(f"{a.label}: {written} decisions written, {skipped} kept, queue '{qid}'")


if __name__ == "__main__":
    main()
