"""Reference-set queues: the cited works of the evaluation reviews, the test and development samples, and the
50-study extraction sample. Each builds the records and loads them into the app's queue (refusing to replace a
queue that already has human decisions)."""
import argparse
import json
import os
import tempfile

from pipeline import common
from scripts import build_reference_queues as brq


def _load(store, q, folder):
    recs = json.load(open(os.path.join(folder, "records.json"), encoding="utf-8"))
    human = [k for k in store.list_keys(f"queues/{q}/decisions/") if "/decisions/ai-" not in k]
    if human:
        raise SystemExit(f"queue '{q}' already has {len(human)} human decisions; not replacing its records")
    cfg = store.get_json(f"queues/{q}/queue.json") or json.load(open(os.path.join(common.ROOT, "queues", q, "queue.json"), encoding="utf-8"))
    store.put_json(f"queues/{q}/queue.json", cfg)
    # abstracts filled in by the enrichment step are better than OpenAlex's empty ones
    rs = common.Records(store)
    for r in recs:
        w = (r.get("meta") or {}).get("openalex_id")
        got = rs.get(w) if w else None
        if got and got.get("abstract") and not r.get("abstract"):
            r["abstract"], r["meta"]["abstract_source"] = got["abstract"], got.get("abstract_source")
    store.put_json(f"queues/{q}/records.json", recs)
    common.say(f"loaded queue '{q}': {len(recs):,} records")
    return len(recs)


def known_items(args):
    store = common.store_from(args)
    with common.Job(store, "cited", "known-items", vars(args)) as job, tempfile.TemporaryDirectory() as tmp:
        brq.known_items(argparse.Namespace(out=tmp), store)
        job.rec["summary"] = f"{_load(store, 'known-items', tmp):,} cited works loaded"


def samples(args):
    store = common.store_from(args)
    with common.Job(store, "samples", "samples", vars(args)) as job, tempfile.TemporaryDirectory() as tmp:
        brq.samples(argparse.Namespace(out=tmp, seed=args.seed), store)
        n1 = _load(store, "test-sample", os.path.join(tmp, "test-sample"))
        n2 = _load(store, "dev-sample", os.path.join(tmp, "dev-sample"))
        draw = json.load(open(os.path.join(tmp, "samples_draw.json")))
        common.save_state(store, "samples", draw)
        job.rec["summary"] = f"test sample {n1:,}, development sample {n2:,} (seed {args.seed})"


def extraction_sample(args):
    store = common.store_from(args)
    with common.Job(store, "extract-ref", "extraction-sample", vars(args)) as job, tempfile.TemporaryDirectory() as tmp:
        brq.extraction(argparse.Namespace(out=tmp, seed=args.seed), store)
        job.rec["summary"] = f"{_load(store, 'extraction-reference', tmp)} studies drawn (seed {args.seed})"
