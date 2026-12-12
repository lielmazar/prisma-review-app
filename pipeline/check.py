"""Check every connector with one small request and record the result for the homepage (study/connectors.json).
Keys are read but never printed."""
from pipeline import common
from pipeline.connectors import arxiv, crossref, models as M, openalex, semanticscholar


S2_TEST = "10.1038/s42256-020-00287-7"  # ASReview, Nature Machine Intelligence 2021 (indexed by Semantic Scholar)


def _try(fn):
    try:
        return {"ok": True, "detail": fn()}
    except Exception as e:  # noqa: BLE001 - report the failure, not the key
        return {"ok": False, "detail": f"{type(e).__name__}: {str(e)[:200]}"}


def run(args):
    store = common.store_from(args)
    res = {
        "OpenAlex": _try(lambda: f"{openalex.count({'search': 'biodiesel machine learning'}):,} works for a test query"),
        "Crossref": _try(lambda: "known DOI found" if crossref.work("10.1136/bmj.n71") else "test DOI not found"),
        "Semantic Scholar": _try(lambda: ("record returned" if semanticscholar.papers_by_doi([S2_TEST]).get(S2_TEST) else "test paper not found")
                                 + f" ({'own key' if semanticscholar._key() else 'shared pool, no key'})"),
        "arXiv": _try(lambda: f"{arxiv.query('abs:biodiesel', max_results=1)[0]:,} preprints for a test query"),
    }
    with common.Job(store, "access", "check", vars(args)) as job:
        for m in common.items(store, "models"):
            if m.get("api") in (None, "none") or m.get("kind") == "baseline":
                continue
            if m.get("kind") == "embedding" or (m.get("version_id") or "").split(".")[0] in ("cohere", "amazon") and "embed" in m.get("version_id", ""):
                res[m["name"]] = _try(lambda m=m: f"{len(M.embed(m, ['test'])[0])}-dimensional vectors")
            else:
                def ping(m=m):
                    r = M.chat(m, "Reply with the word OK.", "OK?", max_tokens=5)
                    job.add_cost(M.cost(m, r["usage"]), r["usage"])
                    return f"replied {r['text'].strip()[:20]!r}"
                res[m["name"]] = _try(ping)
        store.put_json("study/connectors.json", {"checked": common.study.now(), "results": res})
        bad = [k for k, v in res.items() if not v["ok"]]
        job.rec["summary"] = f"{len(res) - len(bad)} of {len(res)} connectors work" + (f"; failing: {', '.join(bad)}" if bad else "")
        for k, v in res.items():
            common.say(f"{'ok  ' if v['ok'] else 'FAIL'} {k}: {v['detail']}")
