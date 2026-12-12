"""Fill in missing abstracts of retrieved works: Crossref first, then Semantic Scholar. Every abstract keeps its source."""
from collections import Counter

from pipeline import common
from pipeline.connectors import crossref, semanticscholar


def run(args):
    store = common.store_from(args)
    recs = common.Records(store)
    ids = common.union_ids(store)
    missing = [w for w in ids if not (recs.get(w) or {}).get("abstract") and (recs.get(w) or {}).get("doi")]
    no_doi = sum(1 for w in ids if not (recs.get(w) or {}).get("abstract") and not (recs.get(w) or {}).get("doi"))
    st = {"union": len(ids), "missing_before": len(missing) + no_doi, "no_doi": no_doi, "checked": no_doi, "filled": 0,
          "by_source": Counter(), "finished": None}
    common.say(f"{len(ids):,} works in the union; {len(missing):,} without an abstract have a DOI, {no_doi:,} have neither")
    with common.Job(store, "enrich", "enrich", vars(args)) as job:
        left = []
        for i, w in enumerate(missing[:args.limit] if args.limit else missing, 1):
            r = recs.get(w)
            try:
                a = crossref.abstract(r["doi"])
            except Exception:  # noqa: BLE001 - a failed lookup leaves the next source to try
                a = ""
            if a:
                recs.put(w, {"abstract": a, "abstract_source": "Crossref"}, keep_abstract=False)
                st["filled"] += 1
                st["by_source"]["Crossref"] += 1
            else:
                left.append(w)
            st["checked"] += 1
            if i % 500 == 0:
                recs.flush()
                common.save_state(store, "enrich", {**st, "by_source": dict(st["by_source"])})
                common.say(f"  Crossref: {i:,} checked, {st['filled']:,} filled")
        for j in range(0, len(left), 500):
            chunk = left[j:j + 500]
            got = semanticscholar.papers_by_doi([recs.get(w)["doi"] for w in chunk])
            for w in chunk:
                p = got.get(recs.get(w)["doi"].lower()) or {}
                if p.get("abstract"):
                    recs.put(w, {"abstract": p["abstract"], "abstract_source": "Semantic Scholar"}, keep_abstract=False)
                    st["filled"] += 1
                    st["by_source"]["Semantic Scholar"] += 1
            recs.flush()
        st["finished"] = common.study.now() if st["checked"] >= st["missing_before"] else None
        st["still_missing"] = st["missing_before"] - st["filled"]
        common.save_state(store, "enrich", {**st, "by_source": dict(st["by_source"])})
        job.rec["summary"] = f"{st['filled']:,} of {st['missing_before']:,} missing abstracts filled ({dict(st['by_source'])})"
        common.say(job.rec["summary"])
