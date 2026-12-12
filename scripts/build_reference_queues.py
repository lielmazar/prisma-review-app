"""Build the records of the reference-set queues from what the app already holds.

  known-items   python scripts/build_reference_queues.py known-items --out queues/known-items
                Works cited by the evaluation reviews (study/split.json), minus works also cited by a seed review,
                plus nominations marked "added". Needs the split to be drawn in the app first.
  samples       python scripts/build_reference_queues.py samples --seed 20261212 --out queues
                From the union of all search runs' work IDs (first runs only), a test sample of 1,000 and a disjoint
                development sample of 200, each stratified by strategy, excluding known studies.
  extraction    python scripts/build_reference_queues.py extraction --seed 20261212 --out queues/extraction-reference
                50 studies drawn from the human-included records of the test sample and the known studies.

Each writes records.json into the given folder (sample: test-sample/ and dev-sample/ under it) and prints what it
did; load the folder with scripts/load_queue.py. Add --local <dev data folder> to read the dev server's store.
Set OPENALEX_MAILTO to your e-mail address for OpenAlex.
"""
import argparse
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from backend import study  # noqa: E402
from backend.store import LocalStore, S3Store  # noqa: E402
try:
    from scripts.load_queue import bucket_from_stack  # noqa: E402
except ImportError:  # pragma: no cover
    bucket_from_stack = None
from scripts import openalex  # noqa: E402

TEST_N, DEV_N, EXTRACT_N = 1000, 200, 50


def stratified(strata, n, rng, exclude=()):
    """Draw n IDs spread evenly across strata (each record belongs to every stratum that retrieved it;
    it is drawn at most once). Returns [(id, stratum)] and the per-stratum sampling weight N_s / n_s."""
    pools = {s: sorted(set(ids) - set(exclude)) for s, ids in strata.items()}
    k = len(pools)
    per = {s: min(len(p), n // k) for s, p in pools.items()}
    # hand the remainder to strata that still have records, largest first
    left = n - sum(per.values())
    for s in sorted(pools, key=lambda s: -len(pools[s])):
        if left <= 0:
            break
        extra = min(left, len(pools[s]) - per[s])
        per[s] += extra
        left -= extra
    taken, out = set(), []
    for s in sorted(pools):
        cand = [x for x in pools[s] if x not in taken]
        rng.shuffle(cand)
        for x in cand[:per[s]]:
            taken.add(x)
            out.append((x, s))
    weights = {s: (len(pools[s]) / sum(1 for _, t in out if t == s)) if any(t == s for _, t in out) else None for s in pools}
    return out, weights


def store_from(a):
    if a.local:
        return LocalStore(a.local)
    if a.bucket:
        return S3Store(a.bucket)
    return S3Store(bucket_from_stack(a.stack))


def write(folder, recs):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "records.json"), "w", encoding="utf-8") as f:
        json.dump(recs, f, ensure_ascii=False, indent=1)


def known_items(a, store):
    split = store.get_json("study/split.json")
    if not split:
        sys.exit("draw the seed/evaluation split in the app first")
    recs = {r["id"]: r for r in store.get_json(f"queues/{study.DOMAIN_Q}/records.json", [])}
    ev = [rid for st in split["stages"].values() for rid in st["evaluation"]]
    sd = [rid for st in split["stages"].values() for rid in st["seed"]]
    def refs_of(rids):
        out = {}
        for rid in rids:
            r = recs[rid]
            oa = (r.get("meta") or {}).get("openalex_id")
            w = openalex.works([oa]).get(oa) if oa else (openalex.work_by_doi(r["doi"]) if r.get("doi") else None)
            out[rid] = [openalex.short(x) for x in (w or {}).get("referenced_works", [])]
        return out
    ev_refs, seed_refs = refs_of(ev), refs_of(sd)
    seed_set = {x for v in seed_refs.values() for x in v}
    cited = defaultdict(set)
    for rid, ws in ev_refs.items():
        for w in ws:
            cited[w].add(rid)
    keep = sorted(w for w in cited if w not in seed_set)
    meta = openalex.works(keep)
    out = []
    for i, wid in enumerate(keep, 1):
        if wid in meta:
            rec = openalex.to_record(meta[wid], f"ki-{i:05d}")
            rec["meta"]["cited_by_reviews"] = sorted(cited[wid])
            out.append(rec)
    no_refs = [rid for rid, v in ev_refs.items() if not v]
    write(a.out, out)
    print(json.dumps({"evaluation_reviews": len(ev), "with_no_reference_list_in_OpenAlex": no_refs,
                      "works_cited": len(cited), "also_cited_by_a_seed_review": len(cited) - len(keep),
                      "records": len(out)}, indent=1))


def samples(a, store):
    runs = [r for r in study.items(store, "search_runs") if not r.get("rerun")]
    strata = defaultdict(set)
    for r in runs:
        ids = store.get_json(f"study/c/search_runs/{r['id']}.ids.json") or []
        strata[r["strategy"]] |= {i for i in ids if i.startswith("W")}
    if len(strata) < 6:
        print(f"warning: only {len(strata)} of 6 strategies have retrieved IDs", file=sys.stderr)
    known = set()
    for r in store.get_json(f"queues/{study.KNOWN_Q}/records.json", []):
        known |= study.ids_of(r)
    rng = random.Random(a.seed)
    test, w_test = stratified(strata, TEST_N, rng, exclude=known)
    dev, w_dev = stratified(strata, DEV_N, rng, exclude=known | {x for x, _ in test})
    for name, draw, weights in (("test-sample", test, w_test), ("dev-sample", dev, w_dev)):
        meta = openalex.works([x for x, _ in draw])
        recs = []
        for i, (wid, s) in enumerate(draw, 1):
            if wid in meta:
                rec = openalex.to_record(meta[wid], f"{'ts' if name == 'test-sample' else 'ds'}-{i:05d}")
                rec["meta"].update({"stratum": s, "weight": weights.get(s),
                                    "retrieved_by": sorted(k for k, v in strata.items() if wid in v)})
                recs.append(rec)
        rng.shuffle(recs)
        write(os.path.join(a.out, name), recs)
        print(name, len(recs), "records; per stratum", dict(Counter(r["meta"]["stratum"] for r in recs)))
    json.dump({"seed": a.seed, "union": len(set().union(*strata.values())) if strata else 0,
               "per_strategy": {k: len(v) for k, v in strata.items()}, "weights_test": w_test, "weights_dev": w_dev},
              open(os.path.join(a.out, "samples_draw.json"), "w"), indent=1)


def extraction(a, store):
    pool = []
    for q in (study.TEST_Q, study.KNOWN_Q):
        fins = study._finals(store, q)
        recs = {r["id"]: r for r in store.get_json(f"queues/{q}/records.json", [])}
        pool += [recs[rid] for rid, f in fins.items() if f["decision"] == "include" and rid in recs]
    rng = random.Random(a.seed)
    pick = sorted(pool, key=lambda r: r["id"])
    rng.shuffle(pick)
    out = []
    for i, r in enumerate(pick[:EXTRACT_N], 1):
        rec = {**r, "id": f"ex-{i:03d}"}
        rec.setdefault("meta", {})["source_record"] = r["id"]
        out.append(rec)
    write(a.out, out)
    print(f"{len(out)} studies drawn from {len(pool)} human-included records")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["known-items", "samples", "extraction"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261212)
    ap.add_argument("--local")
    ap.add_argument("--bucket")
    ap.add_argument("--stack", default="PrismaReviewApp")
    a = ap.parse_args()
    store = store_from(a)
    {"known-items": known_items, "samples": samples, "extraction": extraction}[a.what](a, store)


if __name__ == "__main__":
    main()
