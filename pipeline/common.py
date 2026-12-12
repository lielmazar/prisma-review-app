"""What every pipeline command shares: the data store, registry writes, the job log, the record store and the cost cap."""
import hashlib
import json
import os
import sys
import time
import traceback
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from backend import study  # noqa: E402
from backend.store import LocalStore, S3Store  # noqa: E402

USER = {"sub": "pipeline", "email": "pipeline", "researcher": True}


def bucket_from_stack(stack):
    import boto3
    outs = boto3.client("cloudformation", region_name=os.environ.get("AWS_REGION", "us-east-1")).describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == "DataBucket")


def store_from(args):
    if getattr(args, "local", None):
        return LocalStore(args.local)
    if getattr(args, "bucket", None):
        return S3Store(args.bucket)
    if os.environ.get("DATA_BUCKET"):
        return S3Store(os.environ["DATA_BUCKET"])
    return S3Store(bucket_from_stack(getattr(args, "stack", "PrismaReviewApp")))


def say(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- registry
def items(store, c):
    return study.items(store, c)


def get_item(store, c, iid):
    return store.get_json(f"study/c/{c}/{iid}.json")


def put_item(store, c, iid, body):
    """Write a registry item through the app's own validation and audit log."""
    return study.put_item(store, USER, c, iid, body)


def patch_item(store, c, iid, **extra):
    """Add pipeline fields (outputs, counts, flags) to an existing item without touching its validated fields."""
    key = f"study/c/{c}/{iid}.json"
    obj = store.get_json(key)
    obj.update(extra)
    obj["updated"] = study.now()
    store.put_json(key, obj)
    return obj


def settings(store):
    return store.get_json("study/settings.json", {})


def model(store, mid):
    m = get_item(store, "models", mid)
    if not m:
        names = ", ".join(f"{x['id']} ({x['name']})" for x in items(store, "models")) or "none recorded"
        sys.exit(f"no model '{mid}' in the Models registry; models: {names}")
    return m


def prompt(store, kind, version=None, frozen=None):
    """The newest version of a prompt kind (or a named version); frozen=True requires a frozen one."""
    vs = [p for p in items(store, "prompt_versions") if (p.get("kind") or "screening") == kind]
    if version:
        vs = [p for p in vs if p["version"] == version]
    if frozen:
        vs = [p for p in vs if p.get("frozen")]
    if not vs:
        sys.exit(f"no {'frozen ' if frozen else ''}{kind} prompt{(' ' + version) if version else ''} recorded; "
                 f"edit prompts/ and run: python -m pipeline prompt push")
    return vs[-1]


def state(store, name, default=None):
    return store.get_json(f"study/pipeline/{name}.json", {} if default is None else default)


def save_state(store, name, obj):
    store.put_json(f"study/pipeline/{name}.json", obj)


# ---------------------------------------------------------------- job log
class Job:
    """Records a command run in study/jobs/: what ran, for which plan item, when, the outcome and its cost."""

    def __init__(self, store, item, command, args=None):
        self.store, self.item, self.command = store, item, command
        self.ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        self.key = f"study/jobs/{self.ts}-{hashlib.sha1(command.encode()).hexdigest()[:6]}-{os.urandom(3).hex()}.json"
        self.rec = {"item": item, "command": command, "args": {k: v for k, v in (args or {}).items() if k not in ("func",)},
                    "started": study.now(), "status": "running", "summary": "", "cost_usd": 0.0, "tokens": Counter()}

    def add_cost(self, usd, usage=None):
        self.rec["cost_usd"] = round(self.rec["cost_usd"] + usd, 6)
        for k, v in (usage or {}).items():
            self.rec["tokens"][k] += v

    def __enter__(self):
        self._save()
        return self

    def _save(self):
        rec = dict(self.rec, tokens=dict(self.rec["tokens"]))
        self.store.put_json(self.key, rec)

    def __exit__(self, et, ev, tb):
        self.rec["finished"] = study.now()
        if et is None:
            self.rec["status"] = "done"
        elif et is SystemExit and not ev.code:
            self.rec["status"] = "done"
        else:
            self.rec["status"] = "failed"
            self.rec["summary"] = (self.rec["summary"] + " · " if self.rec["summary"] else "") + (
                str(ev.code) if et is SystemExit else "".join(traceback.format_exception_only(et, ev)).strip())[:500]
        self._save()
        return False


def spent(store):
    return round(sum(j.get("cost_usd") or 0 for j in study.list_jobs(store)), 2)


def check_cap(store, estimate_usd, what):
    cap = settings(store).get("cost_cap_usd")
    used = spent(store)
    say(f"{what}: estimated US${estimate_usd:,.2f}; spent so far US${used:,.2f}; cap {('US$%s' % f'{cap:,.0f}') if cap else 'not set'}")
    if cap is None:
        sys.exit("set the cost cap (Progress page, the cost-cap item) before any paid model run")
    if used + estimate_usd > cap:
        sys.exit(f"stopped: this would pass the cost cap (US${used + estimate_usd:,.2f} > US${cap:,.2f}). "
                 "Raise the cap on the Progress page if that is the decision, and log it as a deviation.")


# ---------------------------------------------------------------- record store
class Records:
    """Title, abstract and metadata of every work the searches retrieved, in 128 shards keyed by OpenAlex ID."""
    SHARDS = 128

    def __init__(self, store):
        self.store, self.cache, self.dirty = store, {}, set()

    def _shard(self, wid):
        return int(wid[1:]) % self.SHARDS if wid[1:].isdigit() else 0

    def _load(self, n):
        if n not in self.cache:
            self.cache[n] = self.store.get_json(f"study/pipeline/records/{n:03d}.json", {})
        return self.cache[n]

    def get(self, wid):
        return self._load(self._shard(wid)).get(wid)

    def many(self, wids):
        return {w: r for w in wids if (r := self.get(w))}

    def put(self, wid, rec, keep_abstract=True):
        sh = self._load(self._shard(wid))
        old = sh.get(wid) or {}
        if keep_abstract and old.get("abstract") and not rec.get("abstract"):
            rec = {**rec, "abstract": old["abstract"], "abstract_source": old.get("abstract_source")}
        sh[wid] = {**old, **rec}
        self.dirty.add(self._shard(wid))

    def all_ids(self):
        out = []
        for n in range(self.SHARDS):
            out += list(self._load(n).keys())
        return out

    def flush(self):
        for n in sorted(self.dirty):
            self.store.put_json(f"study/pipeline/records/{n:03d}.json", self.cache[n])
        self.dirty.clear()


def compact(work):
    """An OpenAlex work as a record-store entry."""
    from pipeline.connectors import openalex
    r = openalex.to_record(work, "")
    return {"title": r["title"], "abstract": r["abstract"], "doi": r["doi"], "year": r["year"], "venue": r["venue"],
            "type": r["type"], "abstract_source": r["meta"]["abstract_source"]}


def first_runs(store):
    """The first (not re-run) search run of each strategy, and model for strategy 5, with its work IDs."""
    out = {}
    for r in items(store, "search_runs"):
        if r.get("rerun") or not r.get("n_ids"):
            continue
        out[(r["strategy"], r.get("model"))] = (r, store.get_json(f"study/c/search_runs/{r['id']}.ids.json") or [])
    return out


def union_ids(store):
    u = set()
    for _, ids in first_runs(store).values():
        u |= {i for i in ids if i.startswith("W")}
    return sorted(u)


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1)
