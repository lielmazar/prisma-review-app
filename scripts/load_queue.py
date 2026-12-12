"""Load a screening queue (queue.json + records.json) into the app's data store.

  python scripts/load_queue.py path/to/queues/domain-reviews            # into the deployed stack
  python scripts/load_queue.py path/to/queues/domain-reviews --local data   # into the dev server's folder

The S3 bucket is read from the CloudFormation stack output (default stack: PrismaReviewApp),
using your normal AWS credentials. Once anyone has recorded a decision in a queue, its records
are not replaced unless you pass --force: record ids and order must stay fixed during screening.
AI raters' decisions (decisions/ai-*) do not block a reload; reload them afterwards with
load_ai_decisions.py --force if the records' drafts changed.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from backend.store import LocalStore, S3Store  # noqa: E402


def bucket_from_stack(stack):
    import boto3
    outs = boto3.client("cloudformation", region_name=os.environ.get("AWS_REGION", "us-east-1")).describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == "DataBucket")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="folder holding records.json (and queue.json); its name is the queue id")
    ap.add_argument("--config", help="queue.json to use instead of the one in the folder")
    ap.add_argument("--local", help="dev data folder instead of S3")
    ap.add_argument("--stack", default="PrismaReviewApp")
    ap.add_argument("--bucket")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    qid = os.path.basename(os.path.normpath(a.folder))
    cfg = json.load(open(a.config or os.path.join(a.folder, "queue.json"), encoding="utf-8"))
    recs = json.load(open(os.path.join(a.folder, "records.json"), encoding="utf-8"))
    ids = [r["id"] for r in recs]
    assert len(ids) == len(set(ids)), "duplicate record ids"
    store = LocalStore(a.local) if a.local else S3Store(a.bucket or bucket_from_stack(a.stack))
    human = [k for k in store.list_keys(f"queues/{qid}/decisions/") if "/decisions/ai-" not in k]
    if human and not a.force:
        sys.exit(f"queue '{qid}' already has {len(human)} human decisions; not replacing it (use --force)")
    if cfg.get("tree"):
        from backend import tree as dtree
        codes = cfg["fields"][cfg.get("tree_field", "primary")]["options"]
        dtree.check(cfg["tree"], codes)
    store.put_json(f"queues/{qid}/queue.json", cfg)
    store.put_json(f"queues/{qid}/records.json", recs)
    print(f"loaded queue '{qid}': {len(recs)} records")


if __name__ == "__main__":
    main()
