"""Title-and-abstract screening by a model, and the API rating of the candidate domain reviews.

  screen --model M --repeat 1                    every work in the union of the first search runs (the model runs)
  screen --model M --sample dev-sample           the development sample, for prompt development: reports sensitivity
  collect --model M --repeat 1                   fetch finished batch results (Anthropic Batch API) and finish

The model answers the eligibility and stage questions; the app's decision tree turns the answers into include,
exclude or unsure. Unsure passes to full-text screening, as a human screener's would. Results are saved in parts
as they come, so a stopped run resumes where it stopped. Every request's tokens and cost go to the job log, and a
run that would pass the cost cap does not start.
"""
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from backend import tree as dtree
from pipeline import common
from pipeline.connectors import models as M
from pipeline.prompts_cmd import parse_json

PART = 2000
OUT_TOKENS = 400


def primary_tree(store):
    cfg = store.get_json("queues/test-sample/queue.json")
    if not cfg:
        cfg = json.load(open(f"{common.ROOT}/queues/test-sample/queue.json", encoding="utf-8"))
    return cfg["tree"]


def decide(tree, reply_text):
    """A model's reply → {"d": include|exclude|unsure, "p": primary stage, "r": reason, "a": answers, "q": quote}."""
    try:
        obj = parse_json(reply_text)
    except ValueError as e:
        return {"d": "unsure", "r": f"unreadable reply: {e}", "a": {}}
    raw = obj.get("answers") or {}
    ans = {k: (v.get("answer") if isinstance(v, dict) else v) for k, v in raw.items()}
    ans = {k: str(v).strip().lower() for k, v in ans.items() if v is not None}
    try:
        res = dtree.evaluate(tree, ans)
    except dtree.TreeError as e:
        return {"d": "unsure", "r": f"incomplete answers: {e}"[:200], "a": ans}
    return {"d": res["decision"], "p": res["primary"], "r": res["reason"], "a": res["path"], "q": str(obj.get("quote") or "")[:300]}


def passes(d):
    return d in ("include", "unsure")


class Results:
    """Screening results saved in immutable parts of PART records, plus the part being filled."""

    def __init__(self, store, name):
        self.store, self.pre = store, f"study/pipeline/{name}/"
        self.parts = sorted(k for k in store.list_keys(self.pre) if k.rsplit("/", 1)[-1].startswith("part-"))
        self.data = {}
        for k in self.parts:
            self.data.update(store.get_json(k) or {})
        self.current = {}
        self.n_part = len(self.parts)
        if self.parts:  # reopen the last part if it is not full
            last = self.store.get_json(self.parts[-1]) or {}
            if len(last) < PART:
                self.current, self.n_part = last, len(self.parts) - 1

    def add(self, rid, res):
        self.data[rid] = res
        self.current[rid] = res
        if len(self.current) >= PART:
            self.flush()
            self.current, self.n_part = {}, self.n_part + 1

    def flush(self):
        if self.current:
            self.store.put_json(f"{self.pre}part-{self.n_part:04d}.json", self.current)


def items_for(store, sample):
    """[(id, text)] for a queue sample, or for the union of the first search runs."""
    if sample == "union":
        recs = common.Records(store)
        out = []
        for w in common.union_ids(store):
            r = recs.get(w) or {}
            out.append((w, f"Title: {r.get('title', '')}\nAbstract: {r.get('abstract') or '(no abstract)'}"))
        return out
    recs = store.get_json(f"queues/{sample}/records.json", [])
    if not recs:
        raise SystemExit(f"queue '{sample}' has no records")
    return [(r["id"], f"Title: {r.get('title', '')}\nAbstract: {r.get('abstract') or '(no abstract)'}") for r in recs]


def estimate(m, system, items, factor):
    sys_t = M.tokens_estimate(system)
    rec_t = sum(M.tokens_estimate(t) for _, t in items)
    u = {"in": rec_t, "out": 150 * len(items), "cache_read": sys_t * len(items)}
    return M.cost(m, u) * factor


def run(args, collect_only=False):
    store = common.store_from(args)
    m = common.model(store, args.model)
    sample = args.sample
    dev = sample != "union"
    p = common.prompt(store, "screening", args.prompt_version, frozen=None if dev else True)
    name = f"screen/{m['id']}-r{args.repeat}-{sample}-{p['version']}"
    tree = primary_tree(store)
    items = items_for(store, sample)
    if args.limit:
        items = items[:args.limit]
    res = Results(store, name)
    st = common.state(store, name + "/state")
    use_batch = bool(m.get("batch")) and m.get("api") in ("anthropic", "fake") and not args.no_batch
    factor = 0.5 if use_batch else 1.0
    todo = [(i, t) for i, t in items if i not in res.data]
    item = "prompt" if dev else "screen"
    with common.Job(store, item, f"{'collect' if collect_only else 'screen'} {m['id']} repeat {args.repeat} {sample}", vars(args)) as job:
        common.say(f"{m['name']}, prompt {p['version']} ({p['sha256'][:12]}…), {sample}: {len(items):,} records, {len(todo):,} to do"
                   + (" (batch, half price)" if use_batch else ""))
        if not collect_only and todo and not st.get("batches_open"):
            est = estimate(m, p["text"], todo, factor)
            if args.estimate:
                common.say(f"estimated cost US${est:,.2f}")
                job.rec["summary"] = f"estimate only: US${est:,.2f} for {len(todo):,} records"
                return
            if m.get("api") != "fake":
                common.check_cap(store, est, "this run")
            if use_batch:
                st.setdefault("batches", [])
                for i in range(0, len(todo), args.batch_size):
                    chunk = todo[i:i + args.batch_size]
                    bid = M.batch_submit(m, [(rid, p["text"], t) for rid, t in chunk], max_tokens=OUT_TOKENS)
                    st["batches"].append({"id": bid, "n": len(chunk), "collected": False, "ids": [rid for rid, _ in chunk]})
                    common.save_state(store, name + "/state", st)
                    common.say(f"  batch {bid}: {len(chunk):,} requests")
                st["batches_open"] = True
                common.save_state(store, name + "/state", st)
            else:
                _sync(m, p, tree, todo, res, job, args.workers, factor)
        if use_batch and st.get("batches"):
            texts = dict(items)
            for b in st["batches"]:
                if b["collected"]:
                    continue
                s = M.batch_status(m, b["id"])
                if s.get("processing_status") != "ended":
                    common.say(f"  batch {b['id']}: {s.get('processing_status')} {s.get('request_counts', '')}")
                    continue
                reqs = [(rid, p["text"], texts[rid]) for rid in b["ids"] if rid in texts] if m.get("api") == "fake" else None
                for cid, r, err in M.batch_results(m, b["id"], reqs):
                    if r is None:
                        st.setdefault("errors", {})[cid] = err
                        continue
                    job.add_cost(M.cost(m, r["usage"]) * factor, r["usage"])
                    res.add(cid, decide(tree, r["text"]))
                b["collected"] = True
                res.flush()
                common.save_state(store, name + "/state", st)
            st["batches_open"] = not all(b["collected"] for b in st["batches"])
            common.save_state(store, name + "/state", st)
            if st["batches_open"]:
                job.rec["summary"] = "batches still processing; run collect later"
                common.say("some batches are still processing: run the same command with collect later")
                return
        res.flush()
        done = [i for i, _ in items if i in res.data]
        counts = Counter(res.data[i]["d"] for i in done)
        job.rec["summary"] = f"{len(done):,} of {len(items):,} screened: {dict(counts)}"
        common.say(job.rec["summary"])
        if len(done) < len(items):
            return
        st.update({"finished": common.study.now(), "prompt": p["version"], "prompt_sha": p["sha256"], "counts": dict(counts)})
        common.save_state(store, name + "/state", st)
        if dev:
            dev_report(store, m, p, sample, res.data)
        else:
            materialise(store, m, args.repeat, p, res.data, job)


def _sync(m, p, tree, todo, res, job, workers, factor):
    def one(rid, text):
        r = M.chat(m, p["text"], text, max_tokens=OUT_TOKENS)
        return rid, r
    n = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, rid, t) for rid, t in todo]
        for f in as_completed(futs):
            try:
                rid, r = f.result()
            except Exception as e:  # noqa: BLE001 - one failed request should not lose the others
                common.say(f"  request failed: {type(e).__name__}: {str(e)[:200]}")
                continue
            job.add_cost(M.cost(m, r["usage"]) * factor, r["usage"])
            res.add(rid, decide(tree, r["text"]))
            n += 1
            if n % 200 == 0:
                res.flush()
                job._save()
                common.say(f"  {n:,} of {len(todo):,}; US${job.rec['cost_usd']:,.2f} so far")
    res.flush()


def dev_report(store, m, p, sample, data):
    """Sensitivity and specificity of the prompt on the reconciled development sample, and the misses to read."""
    truth, unsure = common.study.truth_of(store, sample)
    pred = {rid: ("include" if passes(r["d"]) else "exclude") for rid, r in data.items()}
    c = common.study.confusion(pred, truth)
    recs = {r["id"]: r for r in store.get_json(f"queues/{sample}/records.json", [])}
    misses = [{"id": rid, "title": recs.get(rid, {}).get("title", ""), "model_reason": data[rid].get("r"), "answers": data[rid].get("a")}
              for rid, t in truth.items() if t == "include" and pred.get(rid) == "exclude"]
    rep = {"model": m["id"], "prompt": p["version"], "prompt_sha": p["sha256"], "sample": sample, "confusion": c,
           "misses": misses, "unsure_left_out": unsure, "made": common.study.now()}
    store.put_json(f"study/pipeline/dev-report/{p['version']}-{m['id']}.json", rep)
    sens = c["sensitivity"]["value"]
    common.say(f"development sample: sensitivity {sens}, specificity {c['specificity']['value']}, {len(misses)} missed studies")
    for x in misses[:30]:
        common.say(f"  missed {x['id']}: {x['title'][:90]} — {x['model_reason']}")
    if sens is not None and not p.get("frozen"):
        body = {k: p.get(k) for k in ("kind", "version", "text", "date", "frozen", "note")}
        old = p.get("dev_sensitivity")
        body["dev_sensitivity"] = sens if old is None else min(old, sens)  # the weaker model's sensitivity counts
        common.put_item(store, "prompt_versions", p["id"], body)


def materialise(store, m, repeat, p, data, job):
    """One model run per strategy: decisions on the test-sample records each strategy retrieved, and the works that pass."""
    test = {((r.get("meta") or {}).get("openalex_id")): r["id"] for r in store.get_json("queues/test-sample/records.json", [])}
    sets = {}
    for (strategy, smodel), (run, ids) in common.first_runs(store).items():
        if strategy == "s5" and smodel != m["id"]:
            continue
        sets[strategy] = set(ids)
    total = sum(len(s) for s in sets.values()) or 1
    for strategy, ids in sorted(sets.items()):
        rid = f"{strategy}-{m['id']}-r{repeat}"
        screened = [w for w in ids if w in data]
        share = len(ids) / total
        common.put_item(store, "model_runs", rid, {
            "strategy": strategy, "model": m["id"], "repeat": str(repeat), "prompt_version": p["id"], "status": "done",
            "finished": time.strftime("%Y-%m-%d"), "records_screened": len(screened),
            "cost_usd": round(job.rec["cost_usd"] * share, 2),
            "tokens_in": int(job.rec["tokens"].get("in", 0) * share), "tokens_out": int(job.rec["tokens"].get("out", 0) * share),
            "note": "title-and-abstract screening; cost is this run's share of the screening of the union"})
        common.study.put_run_outputs(store, common.USER, rid, {
            "screening": {test[w]: ("include" if passes(data[w]["d"]) else "exclude") for w in screened if w in test},
            "included": [w for w in screened if passes(data[w]["d"])]})
        common.patch_item(store, "model_runs", rid, stage="title-abstract")
        common.say(f"  model run {rid}: {len(screened):,} screened, {sum(passes(data[w]['d']) for w in screened):,} pass")


# ---------------------------------------------------------------- API rating of the candidate domain reviews
def rate(args):
    """Rate the candidate domain reviews with a model through its API, as the MCP raters do (the same manual)."""
    from backend import manual as mman
    store = common.store_from(args)
    m = common.model(store, args.model)
    q = "domain-reviews"
    cfg, recs = store.get_json(f"queues/{q}/queue.json"), store.get_json(f"queues/{q}/records.json", [])
    rater = store.get_json(f"queues/{q}/rater.json")
    if not (cfg and recs and rater):
        raise SystemExit("the domain-review queue and its rater manual must be loaded first")
    text = mman.render(cfg, rater)
    ver = mman.version(text, cfg["tree"].get("version", "2"))
    ids = [x["id"] for x in dtree.questions(cfg["tree"])]
    system = (text + "\n\nReply with one JSON object and nothing else: {\"answers\": {question id: {\"answer\": "
              "\"yes|no|unclear\", \"quote\": \"...\"}}} answering " + ", ".join(ids) + ".")
    sub = f"ai-{m['id']}"
    done = {k.rsplit("/", 1)[-1][:-5] for k in store.list_keys(f"queues/{q}/decisions/{sub}/")}
    todo = [r for r in recs if r["id"] not in done][:args.limit or None]
    with common.Job(store, "ai-rating", f"rate {m['id']}", vars(args)) as job:
        if m.get("api") != "fake":
            est = estimate(m, system, [(r["id"], (r.get("title") or "") + (r.get("abstract") or "")) for r in todo], 1.0)
            common.check_cap(store, est, "rating")
        for r in todo:
            res = M.chat(m, system, f"Title: {r.get('title', '')}\nAbstract: {r.get('abstract') or '(no abstract)'}", max_tokens=1500)
            job.add_cost(M.cost(m, res["usage"]), res["usage"])
            d = decide(cfg["tree"], res["text"])
            pf = cfg.get("tree_field", "primary")
            obj = {"decision": d["d"], "reason": d.get("r", ""), "fields": {pf: d.get("p"), "stage": [], "flags": []},
                   "path": d.get("a", {}), "note": "", "reviewer": f"{m['name']} (API)", "sub": sub, "ai": True, "via": "api",
                   "model": m["version_id"], "manual_version": ver, "ts": common.study.now()}
            store.put_json(f"queues/{q}/decisions/{sub}/{r['id']}.json", obj)
        job.rec["summary"] = f"{len(todo)} reviews rated by {m['name']}"
        common.say(job.rec["summary"])
