"""The six search strategies. Each run is recorded in Search runs with its query, date and the work IDs found;
every work's title, abstract and metadata go to the record store for screening.

  s1, s2, s6  OpenAlex parameters from the pushed query (prompts/queries/s1.txt, s2.txt, s6.txt)
  s4          citation chaining: works the seed reviews cite and works that cite them, one hop
  s5          the model writes its own query from prompts/query_writer.md; it is checked against OpenAlex first
  s3          the broad pool (strategy 6) ranked by embedding similarity to prompts/queries/s3.txt; the top N kept, where
              N is the mean size of strategies 1 and 2 (the protocol's cut-off) unless --top is given
"""
import math
import time

from pipeline import common
from pipeline.connectors import models as M
from pipeline.connectors import openalex


def _record_run(store, args, strategy, query, ids, model=None, note=""):
    iid = f"{strategy}{'-' + model if model else ''}{'-rerun' if args.rerun else ''}-{time.strftime('%Y%m%d')}"
    common.put_item(store, "search_runs", iid, {
        "strategy": strategy, "model": model, "query": query, "run_date": time.strftime("%Y-%m-%d"),
        "snapshot": common.settings(store).get("snapshot_release") or "live API", "n_records": len(ids),
        "rerun": bool(args.rerun), "note": note})
    res = common.study.put_search_ids(store, common.USER, iid, {"ids": sorted(ids)})
    common.say(f"search run {iid}: {res['n']:,} works, SHA-256 {res['sha256'][:12]}…")
    return iid


def _run_params(store, params, limit=None):
    recs = common.Records(store)
    ids = []
    for i, w in enumerate(openalex.search(params, limit=limit), 1):
        wid = openalex.short(w["id"])
        ids.append(wid)
        recs.put(wid, common.compact(w))
        if i % 5000 == 0:
            recs.flush()
            common.say(f"  {i:,} works")
    recs.flush()
    return ids


def seed_reviews(store):
    split = store.get_json("study/split.json")
    if not split:
        raise SystemExit("draw the seed/evaluation split first")
    recs = {r["id"]: r for r in store.get_json("queues/domain-reviews/records.json", [])}
    out = []
    for st in split["stages"].values():
        for rid in st["seed"]:
            r = recs[rid]
            oa = (r.get("meta") or {}).get("openalex_id")
            w = openalex.works([oa]).get(oa) if oa else (openalex.work_by_doi(r["doi"]) if r.get("doi") else None)
            if w:
                out.append(w)
    return out


def run(args):
    store = common.store_from(args)
    s = args.strategy
    item = "rerun" if args.rerun else {"s3": "semantic", "s5": "llm-query"}.get(s, "search")
    with common.Job(store, item, f"search {s}", vars(args)) as job:
        if s in ("s1", "s2", "s6"):
            p = common.prompt(store, f"query_{s}", args.version)
            queries = openalex.parse_queries(p["text"])
            counts = [openalex.count(q) for q in queries]
            common.say(f"{s}: OpenAlex counts {' + '.join(f'{n:,}' for n in counts)} works for {p['kind']} {p['version']}"
                       + (" (before removing overlaps)" if len(queries) > 1 else ""))
            if args.count_only:
                job.rec["summary"] = f"count only: {counts}"
                return
            ids = []
            for q in queries:
                ids += _run_params(store, q, args.limit)
            ids = sorted(set(ids))
            iid = _record_run(store, args, s, p["text"], ids, note=f"prompt version {p['version']} ({p['sha256'][:12]}…)")
            if s == "s6" and not args.rerun:
                st = common.settings(store)
                st["pool_size"] = len(ids)
                store.put_json("study/settings.json", st)
                common.say(f"pool size recorded in Study facts: {len(ids):,}")
            job.rec["summary"] = f"{iid}: {len(ids):,} works"
        elif s == "s4":
            seeds = seed_reviews(store)
            recs, ids = common.Records(store), set()
            back = {openalex.short(x) for w in seeds for x in w.get("referenced_works", [])}
            meta = openalex.works(sorted(back), select=openalex.SEARCH_SELECT)
            for wid, w in meta.items():
                recs.put(wid, common.compact(w))
                ids.add(wid)
            for w in seeds:
                for c in openalex.citing(w["id"]):
                    wid = openalex.short(c["id"])
                    recs.put(wid, common.compact(c))
                    ids.add(wid)
            recs.flush()
            iid = _record_run(store, args, "s4", f"one hop backward and forward from {len(seeds)} seed reviews", ids,
                              note=f"backward {len(back):,}")
            job.rec["summary"] = f"{iid}: {len(ids):,} works from {len(seeds)} seed reviews"
        elif s == "s5":
            m = common.model(store, args.model)
            p = common.prompt(store, "query_writer", args.version)
            res = M.chat(m, p["text"], "Write the query.", max_tokens=600)
            job.add_cost(M.cost(m, res["usage"]), res["usage"])
            line = next((ln.strip() for ln in res["text"].splitlines() if "filter=" in ln or "search=" in ln), "")
            try:
                params = openalex.parse_query(line)
                n = openalex.count(params)
            except Exception as e:  # noqa: BLE001 - give the model the error once, as the protocol allows
                common.say(f"the query did not run ({e}); asking the model once to fix it")
                res = M.chat(m, p["text"], f"Your query failed with this error: {e}. Reply with a corrected query line only.", max_tokens=600)
                job.add_cost(M.cost(m, res["usage"]), res["usage"])
                line = next((ln.strip() for ln in res["text"].splitlines() if "filter=" in ln or "search=" in ln), "")
                params = openalex.parse_query(line)
                n = openalex.count(params)
            common.say(f"{m['name']} wrote: {line}\nOpenAlex counts {n:,} works")
            if args.count_only:
                return
            ids = _run_params(store, params, args.limit)
            iid = _record_run(store, args, "s5", line, ids, model=m["id"], note=f"query writer {p['version']}")
            job.rec["summary"] = f"{iid}: {len(ids):,} works"
        elif s == "s3":
            semantic(store, args, job)
        else:
            raise SystemExit(f"unknown strategy {s}")


def _cos(a, b):
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def semantic(store, args, job):
    """Rank the broad pool by similarity to the strategy-3 text. Scores are checkpointed, so a stopped run resumes."""
    m = common.model(store, args.model or "embedding")
    p = common.prompt(store, "query_s3", args.version)
    pool = next((ids for (st, _), (_, ids) in common.first_runs(store).items() if st == "s6"), None)
    if not pool:
        raise SystemExit("run strategy 6 (the broad pool) first")
    name = f"semantic{'-rerun' if args.rerun else ''}"
    stt = common.state(store, name)
    if stt.get("prompt_sha") != p["sha256"]:
        stt = {"prompt_sha": p["sha256"], "model": m["id"], "scores": {}}
    q = M.embed(m, [p["text"]], kind="query")[0]
    recs = common.Records(store)
    todo = [w for w in pool if w not in stt["scores"]]
    common.say(f"ranking {len(pool):,} pool works; {len(todo):,} still to embed")
    price = float(m.get("price_in") or 0)
    for i in range(0, len(todo), 960):
        chunk = todo[i:i + 960]
        texts = [f"{(recs.get(w) or {}).get('title', '')}. {(recs.get(w) or {}).get('abstract', '')}" for w in chunk]
        vecs = M.embed(m, texts)
        for w, v in zip(chunk, vecs):
            stt["scores"][w] = round(_cos(q, v), 5)
        toks = sum(M.tokens_estimate(t) for t in texts)
        job.add_cost(toks * price / 1e6, {"in": toks})
        common.save_state(store, name, stt)
        common.say(f"  {min(i + 960, len(todo)):,} of {len(todo):,}")
    top = args.top
    if not top:  # the protocol's cut-off: the mean size of strategies 1 and 2
        sizes = [len(ids) for (st, _), (_, ids) in common.first_runs(store).items() if st in ("s1", "s2")]
        if len(sizes) < 2:
            raise SystemExit("run strategies 1 and 2 first: strategy 3 keeps as many works as their mean size (or pass --top)")
        top = round(sum(sizes) / 2)
    ranked = sorted(stt["scores"], key=lambda w: -stt["scores"][w])[:top]
    iid = _record_run(store, args, "s3", f"top {top:,} of the broad pool by cosine similarity to: {p['text'][:300]}", ranked,
                      note=f"embedding model {m['name']}; text {p['version']} ({p['sha256'][:12]}…)")
    job.rec["summary"] = f"{iid}: top {len(ranked):,} of {len(pool):,}"
