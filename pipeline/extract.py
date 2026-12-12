"""Full-text screening and data extraction by a model, then the synthesis of each run.

  extract --model M --repeat 1     every work that passed title-and-abstract screening in M's runs of that repeat
  synthesise --run RUN             one run's synthesis, stage by stage, citing only the DOIs of its included works

Works with no open full text keep their title-and-abstract decision and are flagged; the paper reports how many.
"""
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from pipeline import common
from pipeline.connectors import models as M
from pipeline.prompts_cmd import parse_json

MAX_CHARS = 60000


def _runs(store, model, repeat):
    return [r for r in common.items(store, "model_runs") if r.get("model") == model and str(r.get("repeat")) == str(repeat)
            and r.get("stage") in ("title-abstract", "full-text")]


def run(args):
    store = common.store_from(args)
    m = common.model(store, args.model)
    p = common.prompt(store, "fulltext", args.prompt_version, frozen=True)
    runs = _runs(store, m["id"], args.repeat)
    if not runs:
        raise SystemExit("screen titles and abstracts for this model and repeat first")
    outs = {r["id"]: store.get_json(f"study/c/model_runs/{r['id']}.out.json") or {} for r in runs}
    ta = set().union(*[set(o.get("included") or []) for o in outs.values()])
    name = f"extract/{m['id']}-r{args.repeat}-{p['version']}"
    st = common.state(store, name)
    res = st.setdefault("results", {})
    todo = [w for w in sorted(ta) if w not in res][:args.limit or None]
    use_doc = m.get("api") in ("anthropic", "bedrock")
    common.say(f"{len(ta):,} works passed title and abstract; {len(todo):,} to read")
    with common.Job(store, "ft-extract", f"extract {m['id']} repeat {args.repeat}", vars(args)) as job:
        if todo and m.get("api") != "fake":
            n_text = sum(1 for w in todo if store.get_bytes(f"fulltext/{w}.txt") or store.get_bytes(f"fulltext/{w}.pdf"))
            est = M.cost(m, {"in": n_text * 12000, "out": n_text * 1000, "cache_read": n_text * M.tokens_estimate(p["text"])})
            common.check_cap(store, est, "full-text extraction")

        def one(w):
            txt = store.get_bytes(f"fulltext/{w}.txt")
            pdf = None if txt else store.get_bytes(f"fulltext/{w}.pdf")
            if not txt and not pdf:
                return w, None
            if txt:
                r = M.chat(m, p["text"], "Article text:\n" + txt.decode("utf-8", "replace")[:MAX_CHARS], max_tokens=2000)
            elif use_doc:
                r = M.chat(m, p["text"], "The article is attached.", max_tokens=2000, document=pdf)
            else:
                return w, None
            return w, r

        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            for i, f in enumerate(as_completed([ex.submit(one, w) for w in todo]), 1):
                try:
                    w, r = f.result()
                except Exception as e:  # noqa: BLE001
                    common.say(f"  failed: {str(e)[:200]}")
                    continue
                if r is None:
                    res[w] = {"include": "no-full-text"}
                    continue
                job.add_cost(M.cost(m, r["usage"]), r["usage"])
                try:
                    obj = parse_json(r["text"])
                except ValueError as e:
                    res[w] = {"include": "unreadable", "reason": str(e)}
                    continue
                inc = str(obj.get("include", "")).lower()
                fields = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (obj.get("fields") or {}).items()}
                quotes = {k: v.get("quote") for k, v in (obj.get("fields") or {}).items() if isinstance(v, dict)}
                res[w] = {"include": "yes" if inc.startswith("y") else "no", "reason": str(obj.get("reason") or "")[:300],
                          "fields": {k: str(v)[:1000] for k, v in fields.items() if v is not None},
                          "quotes": {k: str(v)[:500] for k, v in quotes.items() if v}}
                if i % 50 == 0:
                    common.save_state(store, name, st)
        st["finished"] = common.study.now() if len(res) >= len(ta) else None
        common.save_state(store, name, st)
        counts = Counter(v["include"] for v in res.values())
        job.rec["summary"] = f"{len(res):,} of {len(ta):,} read: {dict(counts)}"
        common.say(job.rec["summary"])
        if st["finished"]:
            _update_runs(store, runs, outs, res)


def _update_runs(store, runs, outs, res):
    ex = {((r.get("meta") or {}).get("openalex_id")): r["id"] for r in store.get_json("queues/extraction-reference/records.json", [])}
    for r in runs:
        o = outs[r["id"]]
        ta = o.get("included") or []
        keep = [w for w in ta if res.get(w, {}).get("include") in ("yes", "no-full-text", "unreadable")]
        extraction = {ex[w]: res[w].get("fields") or {} for w in keep if w in ex and res[w].get("include") == "yes"}
        common.study.put_run_outputs(store, common.USER, r["id"], {"screening": o.get("screening") or {}, "included": keep,
                                                                   "extraction": extraction})
        common.patch_item(store, "model_runs", r["id"], stage="full-text", included_title_abstract=len(ta),
                          no_full_text=sum(1 for w in ta if res.get(w, {}).get("include") == "no-full-text"))
        common.say(f"  run {r['id']}: {len(ta):,} → {len(keep):,} included after full text")


def synthesise(args):
    store = common.store_from(args)
    run = common.get_item(store, "model_runs", args.run)
    if not run:
        raise SystemExit(f"no model run {args.run}")
    m = common.model(store, run["model"])
    p = common.prompt(store, "synthesis", args.prompt_version, frozen=True)
    out = store.get_json(f"study/c/model_runs/{run['id']}.out.json") or {}
    ext = next((common.state(store, k[len('study/pipeline/'):-5]) for k in sorted(store.list_keys(f"study/pipeline/extract/{m['id']}-r{run['repeat']}-"), reverse=True)), {})
    recs = common.Records(store)
    by_stage = defaultdict(list)
    for w in out.get("included") or []:
        e = (ext.get("results") or {}).get(w) or {}
        if e.get("include") != "yes":
            continue
        f = e.get("fields") or {}
        doi = (recs.get(w) or {}).get("doi") or w
        by_stage[f.get("stage") or "unassigned"].append(f"DOI {doi}: " + "; ".join(f"{k}: {v}" for k, v in f.items()))
    body = "\n\n".join(f"Stage {st} ({len(v)} records)\n" + "\n".join(v) for st, v in sorted(by_stage.items()))
    with common.Job(store, "synthesis", f"synthesise {run['id']}", vars(args)) as job:
        if m.get("api") != "fake":
            common.check_cap(store, M.cost(m, {"in": M.tokens_estimate(body), "out": 35000}), "synthesis")
        r = M.chat(m, p["text"], body or "No records.", max_tokens=args.max_tokens)
        job.add_cost(M.cost(m, r["usage"]), r["usage"])
        store.put_json(f"study/pipeline/synthesis/{run['id']}.json", {"run": run["id"], "model": m["id"], "prompt": p["version"],
                                                                       "text": r["text"], "usage": r["usage"], "made": common.study.now(),
                                                                       "records": sum(len(v) for v in by_stage.values())})
        common.patch_item(store, "model_runs", run["id"], synthesis=True)
        job.rec["summary"] = f"{run['id']}: {len(r['text'].split()):,} words from {sum(len(v) for v in by_stage.values())} records"
        common.say(job.rec["summary"])


def synthesise_all(args):
    store = common.store_from(args)
    for r in common.items(store, "model_runs"):
        if r.get("stage") == "full-text" and not r.get("synthesis") and (not args.model or r["model"] == args.model):
            args.run = r["id"]
            synthesise(args)
            time.sleep(0.2)
