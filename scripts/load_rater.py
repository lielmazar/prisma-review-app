"""Load the AI rater text (guides/<queue>/rater.json) that the MCP server combines with the queue's tree and
lists into the screening manual, and print the manual version raters will see.

  python scripts/load_rater.py guides/domain-reviews/rater.json domain-reviews [--local data]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from backend import manual  # noqa: E402
from backend.store import LocalStore, S3Store  # noqa: E402
from scripts.load_queue import bucket_from_stack  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rater")
    ap.add_argument("queue")
    ap.add_argument("--local")
    ap.add_argument("--stack", default="PrismaReviewApp")
    ap.add_argument("--bucket")
    a = ap.parse_args()
    rater = json.load(open(a.rater, encoding="utf-8"))
    store = LocalStore(a.local) if a.local else S3Store(a.bucket or bucket_from_stack(a.stack))
    cfg = store.get_json(f"queues/{a.queue}/queue.json")
    if not cfg:
        sys.exit(f"load queue '{a.queue}' first")
    text = manual.render(cfg, rater)
    for ex in rater.get("examples", []):  # the worked examples must pass the server's own checks
        res, problems = manual.check_rating(cfg, {"title": ex["title"], "abstract": ex["abstract"]}, ex["answers"])
        if problems:
            sys.exit(f"example '{ex['title'][:40]}': {problems}")
    store.put_json(f"queues/{a.queue}/rater.json", rater)
    print(f"rater manual for '{a.queue}': {manual.version(text, cfg['tree'].get('version', '2'))}, "
          f"{len(text.split())} words")


if __name__ == "__main__":
    main()
