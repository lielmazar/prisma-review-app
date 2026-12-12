"""Load or replace a queue's screening guide (the cards behind the ? icon).

  python scripts/load_guide.py guides/domain-reviews/guide.json domain-reviews
  python scripts/load_guide.py guides/domain-reviews/guide.json domain-reviews --local data

Unlike records, a guide can be replaced at any time; S3 versioning keeps every earlier version,
so the guide in force at any decision can be recovered for the audit trail.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from backend.store import LocalStore, S3Store  # noqa: E402
from load_queue import bucket_from_stack  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("guide")
    ap.add_argument("queue")
    ap.add_argument("--local")
    ap.add_argument("--stack", default="PrismaReviewApp")
    ap.add_argument("--bucket")
    a = ap.parse_args()
    g = json.load(open(a.guide, encoding="utf-8"))
    assert g.get("cards"), "guide has no cards"
    store = LocalStore(a.local) if a.local else S3Store(a.bucket or bucket_from_stack(a.stack))
    if store.get_json(f"queues/{a.queue}/queue.json") is None:
        sys.exit(f"no queue '{a.queue}'")
    store.put_json(f"queues/{a.queue}/guide.json", g)
    print(f"guide loaded for '{a.queue}': {len(g['cards'])} cards")


if __name__ == "__main__":
    main()
