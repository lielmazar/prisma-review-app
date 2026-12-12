"""Starts the scripted steps of the work plan by themselves, as soon as what they wait for is done.

Every five minutes (an EventBridge schedule) and whenever a pipeline build ends, the API Lambda calls tick(). It
computes the plan (study.plan), works out which pipeline commands are due, and starts each one as a build of the
pipeline project (CodeBuild runs `python -m pipeline <args>` on a copy of this repository, with the same job log).

A task is due when
- every item its plan item waits for is done (the dependencies of backend/plan_spec.py),
- its own result is not there yet (a search run recorded, a queue loaded, a lock written, ...),
- it is not running already, and at most MAX_RUNNING builds are running,
- for an AI task: the cost cap has been recorded (the pipeline also stops before passing it).
A failed task is tried again after RETRY_AFTER, at most MAX_FAILS times in a row; then it waits for a researcher to
press Run now. A task that ended well but whose result is still missing (a batch still processing at the model
provider) runs again after its own interval.

Not automatic, on purpose: everything people do; the AI raters' ratings (their own MCP accounts); prompt
development (people read the misses); public commits of the hashes; the Zenodo upload.

Keys:
  study/auto/tasks/<key>.json    one task: its command and every build started for it
  study/auto/state.json          the last tick: each task's state, for the homepage
  study/auto/lock.json           keeps two ticks from starting the same task
"""
import json
import os
import re
import time
import uuid

try:
    from . import study
except ImportError:
    import study

MAX_RUNNING = 3
MAX_FAILS = 3
RETRY_AFTER = 30 * 60
AGAIN_AFTER = 6 * 3600
RERUN_DAYS = 90
SPLIT_SEED = 20261212
PIPE_USER = {"sub": "pipeline", "email": "automatic run", "researcher": True}
IN_FLIGHT = ("queued", "running")


def now_ts():
    return time.time()


def iso(t=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t if t is not None else now_ts()))


def parse_iso(s):
    try:
        return time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except (TypeError, ValueError):
        return None


def task_key(argv):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", "-".join(a.lstrip("-") for a in argv)).strip("-")[:120]


class Task:
    def __init__(self, item, argv, done, ai=False, again=AGAIN_AFTER, ready=True, why="", inline=None, title=""):
        self.item, self.argv, self.done, self.ai, self.again = item, argv, bool(done), ai, again
        self.ready, self.why, self.inline = ready, why, inline
        self.key = task_key(argv) if argv else item
        self.title = title or ("python -m pipeline " + " ".join(argv) if argv else item)


# ---------------------------------------------------------------- what is due
def tasks(store, p):
    """Every automatic task of the plan, with whether its result is there and any extra condition."""
    st = {x["id"]: x for x in p["steps"]}
    s = p["settings"]
    qp = p["queues"]
    models = study.items(store, "models")
    llms = [m["id"] for m in models if m.get("kind") in ("proprietary", "open")]
    runs = study.items(store, "model_runs")
    searches = study.items(store, "search_runs")
    first = {(x["strategy"], x.get("model")) for x in searches if not x.get("rerun") and x.get("n_ids")}
    first_strats = {k[0] for k in first}
    reruns = {x["strategy"] for x in searches if x.get("rerun") and x.get("n_ids")}
    locks = {l["name"] for l in study.list_locks(store, None) if l}
    done = lambda iid: st[iid]["status"] == "done"
    out = [Task("access", ["check"], done("access"), again=12 * 3600)]

    out.append(Task("split", None, bool(store.get_json("study/split.json")), inline=draw_split,
                    title=f"draw the seed/evaluation split (seed {SPLIT_SEED})"))
    out.append(Task("cited", ["known-items"], qp[study.KNOWN_Q]["records"] > 0))
    for sx in ("s1", "s2", "s4", "s6"):
        out.append(Task("search", ["search", "--strategy", sx], sx in first_strats))
    for m in llms:
        out.append(Task("llm-query", ["search", "--strategy", "s5", "--model", m], ("s5", m) in first, ai=True))
    out.append(Task("semantic", ["search", "--strategy", "s3"], "s3" in first_strats, ai=True))
    out.append(Task("enrich", ["enrich"], done("enrich")))
    out.append(Task("samples", ["samples"], qp[study.TEST_Q]["records"] > 0 and qp[study.DEV_Q]["records"] > 0))
    out.append(Task("lock", ["lock"], "reference" in locks))

    scr = [x for x in study.items(store, "prompt_versions") if (x.get("kind") or "screening") == "screening"]
    final, newest = s.get("prompt_final"), (scr[-1]["version"] if scr else None)
    out.append(Task("freeze", ["freeze"], any(x.get("frozen") for x in scr), ready=bool(final) and final == newest,
                    why="waits for the final screening prompt to be recorded" if not final else f"the final version recorded ({final}) is not the newest screening prompt ({newest}): push it again so it is the newest, or record {newest} as final"))

    ex = qp[study.EXTRACT_Q]
    out.append(Task("extract-ref", ["extraction-sample"], ex["records"] > 0))
    out.append(Task("extract-ref", ["lock", "--name", "extraction", "--queues", study.EXTRACT_Q], "extraction" in locks,
                    ready=ex["records"] > 0 and ex["final"] >= ex["records"], why="waits for the 50 extractions to be reconciled"))
    out.append(Task("baselines", ["baselines"], done("baselines")))

    for m in llms:
        for r in (1, 2, 3):
            mine = [x for x in runs if x.get("model") == m and str(x.get("repeat")) == str(r) and x.get("status") == "done"]
            open_batches = any((store.get_json(k) or {}).get("batches_open")
                               for k in store.list_keys(f"study/pipeline/screen/{m}-r{r}-union-") if k.endswith("/state.json"))
            verb = "collect" if open_batches else "screen"
            out.append(Task("screen", [verb, "--model", m, "--repeat", str(r)], bool(mine), ai=True,
                            again=20 * 60 if open_batches else AGAIN_AFTER))
    out.append(Task("fulltext", ["fulltext"], done("fulltext")))
    for m in llms:
        for r in (1, 2, 3):
            got = any(x.get("model") == m and str(x.get("repeat")) == str(r) and x.get("stage") == "full-text" for x in runs)
            out.append(Task("ft-extract", ["extract", "--model", m, "--repeat", str(r)], got, ai=True))
    out.append(Task("synthesis", ["synthesise-all"], done("synthesis"), ai=True, again=3600))

    starts = [parse_iso(x.get("created")) for x in searches if not x.get("rerun") and x.get("n_ids")]
    due_at = (min(t for t in starts if t) + RERUN_DAYS * 86400) if any(starts) else None
    for sx in ("s1", "s2", "s3"):
        out.append(Task("rerun", ["search", "--strategy", sx, "--rerun"], sx in reruns, ai=sx == "s3",
                        ready=bool(due_at) and now_ts() >= due_at,
                        why=f"not before {iso(due_at)[:10]} (three months after the first searches)" if due_at else "after the first searches"))
    out.append(Task("verify", ["verify"], done("verify")))
    out.append(Task("outcomes", ["export"], done("outcomes")))
    out.append(Task("deposit", ["deposit"], False))  # done once it has succeeded (see _succeeded)
    return out


def draw_split(store):
    return study.put_split(store, PIPE_USER, {"seed": SPLIT_SEED})


# ---------------------------------------------------------------- the runner
class CodeBuildRunner:
    """Starts `python -m pipeline <argv>` as a build of the pipeline project and reads back its status."""

    def __init__(self, project=None):
        import boto3
        self.project = project or os.environ["PIPELINE_PROJECT"]
        self.cb = boto3.client("codebuild")

    def start(self, item, argv):
        r = self.cb.start_build(projectName=self.project, environmentVariablesOverride=[
            {"name": "PIPELINE_ARGV", "value": json.dumps(argv), "type": "PLAINTEXT"},
            {"name": "PIPELINE_ITEM", "value": item, "type": "PLAINTEXT"}])
        return r["build"]["id"]

    def status(self, ids):
        out = {}
        for i in range(0, len(ids), 100):
            for b in self.cb.batch_get_builds(ids=ids[i:i + 100])["builds"]:
                st = b["buildStatus"]
                out[b["id"]] = {"status": "running" if st == "IN_PROGRESS" else ("succeeded" if st == "SUCCEEDED" else "failed"),
                                "phase": b.get("currentPhase"),
                                "finished": b["endTime"].strftime("%Y-%m-%dT%H:%M:%SZ") if b.get("endTime") else None,
                                "log": (b.get("logs") or {}).get("deepLink")}
        return out


# ---------------------------------------------------------------- ledger
def _tkey(key):
    return f"study/auto/tasks/{key}.json"


def ledger(store, key):
    return store.get_json(_tkey(key)) or {"key": key, "runs": [], "fails": 0}


def _in_flight(led):
    return bool(led["runs"]) and led["runs"][-1]["status"] in IN_FLIGHT


def _succeeded(led):
    return any(r["status"] == "succeeded" for r in led["runs"])


def _start(store, runner, t, why, by="automatic"):
    led = ledger(store, t.key)
    led.update({"item": t.item, "argv": t.argv, "title": t.title})
    if t.inline:
        try:
            t.inline(store)
            led["runs"].append({"status": "succeeded", "started": iso(), "finished": iso(), "by": by, "why": why})
            led["fails"] = 0
        except Exception as e:  # noqa: BLE001 - recorded on the task, shown on the homepage
            led["runs"].append({"status": "failed", "started": iso(), "finished": iso(), "by": by, "error": str(e)[:300]})
            led["fails"] += 1
    else:
        bid = runner.start(t.item, t.argv)
        led["runs"].append({"build": bid, "status": "queued", "started": iso(), "by": by, "why": why})
    led["runs"] = led["runs"][-20:]
    store.put_json(_tkey(t.key), led)
    return led


def refresh(store, runner):
    """Bring the status of every build still in flight up to date."""
    leds = {k: v for k, v in store.get_many([k for k in store.list_keys("study/auto/tasks/") if k.endswith(".json")]).items() if v}
    pending = {v["runs"][-1]["build"]: k for k, v in leds.items() if _in_flight(v) and v["runs"][-1].get("build")}
    if not pending:
        return leds
    for bid, info in runner.status(list(pending)).items():
        k = pending[bid]
        led = leds[k]
        run = led["runs"][-1]
        if info["status"] != run["status"] or info.get("log") != run.get("log"):
            run.update({kk: v for kk, v in info.items() if v is not None})
            if info["status"] == "failed":
                led["fails"] = led.get("fails", 0) + 1
            elif info["status"] == "succeeded":
                led["fails"] = 0
            store.put_json(k, led)
    return leds


def _take_lock(store):
    cur = store.get_json("study/auto/lock.json")
    if cur and now_ts() - cur.get("t", 0) < 90:
        return None
    token = uuid.uuid4().hex
    store.put_json("study/auto/lock.json", {"token": token, "t": now_ts()})
    time.sleep(float(os.environ.get("AUTO_LOCK_WAIT", "1.0")))
    cur = store.get_json("study/auto/lock.json")
    return token if cur and cur.get("token") == token else None


# ---------------------------------------------------------------- the tick
def tick(store, runner):
    token = _take_lock(store)
    if not token:
        return {"skipped": "another check is running"}
    try:
        leds = refresh(store, runner)
        led_of = lambda key: leds.get(_tkey(key)) or {"key": key, "runs": [], "fails": 0}
        p = study.plan(store, PIPE_USER)
        st = {x["id"]: x for x in p["steps"]}
        cap = p["settings"].get("cost_cap_usd")
        all_tasks = tasks(store, p)
        running = sum(1 for t in all_tasks if t.argv and _in_flight(led_of(t.key)))
        rows, started = [], []
        for t in all_tasks:
            led = led_of(t.key)
            waits = [a for a in st[t.item]["after"] if st[a]["status"] != "done"]
            last = led["runs"][-1] if led["runs"] else None
            ended = parse_iso((last or {}).get("finished")) or 0
            if t.done or (t.item == "deposit" and _succeeded(led)):
                state, why = "done", ""
            elif _in_flight(led):
                state, why = "running", f"started {last['started'][:16].replace('T', ' ')} UTC"
            elif waits:
                state, why = "waiting", "waits for: " + "; ".join(st[a]["title"] for a in waits)
            elif not t.ready:
                state, why = "waiting", t.why
            elif t.ai and not cap:
                state, why = "waiting", "AI step: waits for the cost cap to be recorded"
            elif last and last["status"] == "failed" and led.get("fails", 0) >= MAX_FAILS:
                state, why = "failed", f"failed {led['fails']} times in a row; press Run now after fixing the cause"
            elif last and last["status"] == "failed" and now_ts() - ended < RETRY_AFTER:
                state, why = "failed", "failed; tries again " + iso(ended + RETRY_AFTER)[11:16] + " UTC"
            elif last and last["status"] == "succeeded" and now_ts() - ended < t.again:
                state, why = "waiting", "ran " + last["finished"][:16].replace("T", " ") + " UTC; result not complete yet, runs again " + iso(ended + t.again)[5:16].replace("T", " ") + " UTC"
            elif not t.inline and running >= MAX_RUNNING:
                state, why = "due", f"queued behind {running} running builds"
            else:
                led = _start(store, runner, t, "its dependencies are done")
                leds[_tkey(t.key)] = led
                if not t.inline:
                    running += 1
                state, why = ("running", "started now") if not t.inline else (led["runs"][-1]["status"], led["runs"][-1].get("error", ""))
                started.append(t.key)
            rows.append({"key": t.key, "item": t.item, "title": t.title, "ai": t.ai, "state": state, "why": why,
                         "last": {k: last.get(k) for k in ("status", "started", "finished", "by", "log", "error")} if last else None})
        out = {"checked": iso(), "started": started, "tasks": rows}
        store.put_json("study/auto/state.json", out)
        return out
    finally:
        cur = store.get_json("study/auto/lock.json")
        if cur and cur.get("token") == token:
            store.delete("study/auto/lock.json")


def run_now(store, runner, user, key):
    """A researcher starts one task now, whatever its waits (the pipeline still checks its own preconditions)."""
    study._need(user)
    p = study.plan(store, PIPE_USER)
    t = next((x for x in tasks(store, p) if x.key == key), None)
    if t is None:
        raise study.StudyError(404, "no such automatic task")
    if _in_flight(ledger(store, key)):
        raise study.StudyError(409, "this task is already running")
    led = _start(store, runner, t, "Run now", by=user["email"])
    led["fails"] = 0
    store.put_json(_tkey(key), led)
    return led


def state(store, user=None, **_):
    return store.get_json("study/auto/state.json") or {"checked": None, "tasks": []}
