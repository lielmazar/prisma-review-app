"""Check every DOI the syntheses cite, and draw the sample of claims two people check against their sources.

A DOI fails when doi.org does not know it. A DOI that resolves but is not among the run's included works is
flagged too: the synthesis cited something it was not given. Claims are sentences that cite at least one DOI,
drawn at random (fixed seed) evenly across models, and added to Synthesis claims as not checked yet.
"""
import random
import re
from collections import defaultdict

from pipeline import common
from pipeline.connectors import crossref

DOI = re.compile(r"10\.\d{4,9}/[^\s\]\[;,)]+")


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?\]])\s+(?=[A-Z])", text or "") if s.strip()]


def run(args):
    store = common.store_from(args)
    syn = {k: store.get_json(k) for k in store.list_keys("study/pipeline/synthesis/") if k.endswith(".json")}
    if not syn:
        raise SystemExit("no syntheses yet")
    recs = common.Records(store)
    with common.Job(store, "verify", "verify", vars(args)) as job:
        cited = defaultdict(set)
        claims = []
        for s in syn.values():
            out = store.get_json(f"study/c/model_runs/{s['run']}.out.json") or {}
            given = {((recs.get(w) or {}).get("doi") or "").lower() for w in out.get("included") or []}
            for sent in sentences(s["text"]):
                dois = [d.rstrip(".").lower() for d in DOI.findall(sent)]
                for d in dois:
                    cited[d].add((s["run"], d in given))
                if dois:
                    claims.append({"run": s["run"], "model": s["model"], "claim": sent[:3000], "dois": " ".join(sorted(set(dois)))})
        res = {}
        for d in sorted(cited):
            try:
                res[d] = crossref.resolves(d)
            except Exception:  # noqa: BLE001
                res[d] = None
        not_given = sorted({d for d, xs in cited.items() if any(not g for _, g in xs)})
        rng = random.Random(args.seed)
        by_model = defaultdict(list)
        for c in claims:
            by_model[c["model"]].append(c)
        per = max(1, args.claims // max(1, len(by_model)))
        drawn = []
        for mdl in sorted(by_model):
            xs = sorted(by_model[mdl], key=lambda c: (c["run"], c["claim"]))
            rng.shuffle(xs)
            drawn += xs[:per]
        existing = {(c.get("run"), c.get("claim")) for c in common.items(store, "claims")}
        added = 0
        for i, c in enumerate(drawn, 1):
            if (c["run"], c["claim"]) in existing:
                continue
            common.put_item(store, "claims", f"claim-{args.seed}-{i:03d}",
                            {"run": c["run"], "claim": c["claim"], "dois": c["dois"][:500], "verdict": "unchecked"})
            added += 1
        st = {"dois": len(res), "resolved": sum(1 for v in res.values() if v), "not_resolved": sorted(d for d, v in res.items() if v is False),
              "unchecked": sorted(d for d, v in res.items() if v is None), "cited_not_given": not_given,
              "claims_total": len(claims), "claims_drawn": len(drawn), "claims_added": added, "seed": args.seed,
              "finished": common.study.now()}
        common.save_state(store, "verify", st)
        job.rec["summary"] = (f"{st['resolved']} of {st['dois']} DOIs resolve; {len(st['not_resolved'])} do not; "
                              f"{len(not_given)} cited but not given; {added} claims added for checking")
        common.say(job.rec["summary"])
