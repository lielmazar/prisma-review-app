"""Move an AI's draft decisions out of the raters' area into the queue's design aid.

  python scripts/park_design_aid.py domain-reviews --name claude            # S3 (stack output)
  python scripts/park_design_aid.py domain-reviews --name claude --local data

Decisions under queues/<q>/decisions/ai-<name>/ are copied to queues/<q>/design_aid/<name>/ and then deleted
from decisions/ (in the versioned bucket a delete leaves the earlier versions recoverable). Design-aid
classifications inform the research design; they are never ratings, so reconciliation and agreement
statistics do not see them.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from backend.store import LocalStore, S3Store  # noqa: E402
from scripts.load_queue import bucket_from_stack  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("queue")
    ap.add_argument("--name", default="claude")
    ap.add_argument("--local")
    ap.add_argument("--stack", default="PrismaReviewApp")
    ap.add_argument("--bucket")
    a = ap.parse_args()
    store = LocalStore(a.local) if a.local else S3Store(a.bucket or bucket_from_stack(a.stack))
    src, dst = f"queues/{a.queue}/decisions/ai-{a.name}/", f"queues/{a.queue}/design_aid/{a.name}/"
    keys = [k for k in store.list_keys(src) if k.endswith(".json")]
    for k in keys:
        obj = store.get_json(k)
        obj["parked"] = "design aid, not a rating"
        store.put_json(dst + k[len(src):], obj)
    for k in keys:
        store.delete(k)
    print(f"parked {len(keys)} decisions from {src} to {dst}")


if __name__ == "__main__":
    main()
