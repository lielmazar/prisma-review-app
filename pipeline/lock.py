"""Lock the human reference set, and later freeze the prompts; each writes its hashes to hashes/ for a public commit.

This replaces registration: the hashes go into the public GitHub repository, so the commit dates show that the
reference labels were fixed before the prompt was developed, and the prompts before any test run.

  python -m pipeline lock                         reference labels: domain reviews, known studies, test and development samples
  python -m pipeline freeze                       newest version of every prompt and query
  python -m pipeline lock --name extraction --queues extraction-reference
"""
import json
import os
import time

from pipeline import common

PROMPT_KINDS = ["screening", "fulltext", "synthesis", "query_writer", "query_s1", "query_s2", "query_s3", "query_s6"]


def _write(out, name, rec, lines):
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, f"{name}.json")
    json.dump(rec, open(path, "w", encoding="utf-8"), indent=1)
    with open(os.path.join(out, "HASHES.md"), "a", encoding="utf-8") as f:
        f.write(f"\n## {name} — {time.strftime('%Y-%m-%d')}\n\n" + "".join(f"- {ln}\n" for ln in lines))
    common.say(f"written to {path} and {out}/HASHES.md. Publish them now:\n"
               f"  git add {out} && git commit -m 'Hashes: {name}' && git push\n"
               "and add the commit link to Study facts (Public commits holding the lock and prompt hashes).")
    return path


def run(args):
    store = common.store_from(args)
    queues = args.queues.split(",") if args.queues else ["domain-reviews", "known-items", "test-sample", "dev-sample"]
    item = "extract-ref" if "extraction-reference" in queues else "lock"
    with common.Job(store, item, f"lock {args.name}", vars(args)) as job:
        for q in queues:
            p = common.study.queue_progress(store, q)
            if not p["exists"] or p["final"] < p["records"] or not p["records"]:
                raise SystemExit(f"queue {q}: {p.get('final', 0)} of {p.get('records', 0)} reconciled; reconcile all before locking")
        lk = store.get_json(f"study/locks/{args.name}.json") or common.study.put_lock(store, common.USER, args.name, {"queues": queues})
        _write(args.out, f"lock-{args.name}", {"lock": lk, "written": common.study.now()},
               [f"Reference labels ({', '.join(lk['queues'])}), locked {lk['locked']}: SHA-256 `{lk['sha256']}` ({lk['bytes']:,} bytes)"])
        job.rec["summary"] = f"{args.name}: SHA-256 {lk['sha256'][:12]}…"
        common.say(job.rec["summary"])


def freeze(args):
    store = common.store_from(args)
    with common.Job(store, "freeze", "freeze", vars(args)) as job:
        if not store.get_json("study/locks/reference.json"):
            raise SystemExit("lock the reference set first (python -m pipeline lock)")
        frozen = []
        for kind in PROMPT_KINDS:
            vs = [p for p in common.items(store, "prompt_versions") if (p.get("kind") or "screening") == kind]
            if not vs:
                continue
            p = vs[-1]
            if not p.get("frozen"):
                body = {k: p.get(k) for k in ("kind", "version", "text", "date", "dev_sensitivity", "note")}
                body["frozen"] = True
                common.put_item(store, "prompt_versions", p["id"], body)
            frozen.append({"kind": kind, "version": p["version"], "sha256": p["sha256"]})
        if not any(p["kind"] == "screening" for p in frozen):
            raise SystemExit("no screening prompt to freeze")
        _write(args.out, "prompts", {"prompts": frozen, "written": common.study.now()},
               [f"Prompt {p['kind']} {p['version']}: SHA-256 `{p['sha256']}`" for p in frozen])
        job.rec["summary"] = f"{len(frozen)} prompts frozen: " + ", ".join(f"{p['kind']} {p['version']}" for p in frozen)
        common.say(job.rec["summary"])
