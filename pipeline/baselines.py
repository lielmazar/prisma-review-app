"""The two non-AI baselines, scored on the test sample like the model runs (standard library only, fixed seed).

1. TF-IDF and logistic regression, trained on the reconciled development sample; the threshold is the highest
   score that keeps sensitivity at least 0.95 on the development sample (stated in the paper as in-sample).
2. An active-learning simulation on the test sample: records are screened in the order the classifier, retrained
   after every 10 records, ranks highest; screening stops after 50 excluded records in a row, or at the end. It
   reports the work saved at 95 % recall and the screening decisions at the stopping point (unscreened = exclude).
"""
import math
import random
import re
from collections import Counter

from pipeline import common

TOKEN = re.compile(r"[a-z][a-z0-9-]{1,}")
STOP = set("the of and in to a for with on by is are was were from as an at this that be or we our using based its it".split())


def tokens(text):
    return [t for t in TOKEN.findall((text or "").lower()) if t not in STOP]


class Tfidf:
    def __init__(self, docs, min_df=2):
        df = Counter(t for d in docs for t in set(tokens(d)))
        n = len(docs)
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items() if c >= min_df}

    def vec(self, doc):
        tf = Counter(t for t in tokens(doc) if t in self.idf)
        v = {t: c * self.idf[t] for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}


class Logistic:
    def __init__(self, l2=1e-3, epochs=30, lr=0.5, seed=1):
        self.w, self.b, self.l2, self.epochs, self.lr, self.rng = {}, 0.0, l2, epochs, lr, random.Random(seed)

    def fit(self, X, y):
        pos = sum(y) or 1
        wpos = (len(y) - pos) / pos if pos else 1.0  # balance the classes
        idx = list(range(len(X)))
        for _ in range(self.epochs):
            self.rng.shuffle(idx)
            for i in idx:
                p = self.score(X[i])
                g = (p - y[i]) * (wpos if y[i] else 1.0)
                for t, x in X[i].items():
                    self.w[t] = self.w.get(t, 0.0) - self.lr * (g * x + self.l2 * self.w.get(t, 0.0))
                self.b -= self.lr * g
        return self

    def score(self, x):
        z = self.b + sum(self.w.get(t, 0.0) * v for t, v in x.items())
        return 1 / (1 + math.exp(-max(-30, min(30, z))))


def _text(r):
    return f"{r.get('title', '')} {r.get('abstract', '')}"


def threshold_for(scores, labels, target=0.95):
    pos = sorted((s for s, y in zip(scores, labels) if y), reverse=True)
    if not pos:
        return 0.5
    k = max(1, math.ceil(target * len(pos)))
    return pos[k - 1]


def tfidf_lr(dev, dev_truth, test):
    vec = Tfidf([_text(r) for r in dev + test])
    X = [vec.vec(_text(r)) for r in dev if r["id"] in dev_truth]
    y = [1 if dev_truth[r["id"]] == "include" else 0 for r in dev if r["id"] in dev_truth]
    clf = Logistic().fit(X, y)
    thr = threshold_for([clf.score(x) for x in X], y)
    return {r["id"]: ("include" if clf.score(vec.vec(_text(r))) >= thr else "exclude") for r in test}, thr


def active_learning(test, truth, seed=20261212, step=10, stop_after=50):
    """Simulated prioritised screening with the human labels as the oracle."""
    rng = random.Random(seed)
    lab = [r for r in test if r["id"] in truth]
    vec = Tfidf([_text(r) for r in lab])
    X = {r["id"]: vec.vec(_text(r)) for r in lab}
    pos = [r["id"] for r in lab if truth[r["id"]] == "include"]
    neg = [r["id"] for r in lab if truth[r["id"]] == "exclude"]
    if not pos or not neg:
        return {}, {"error": "the test sample needs both included and excluded records"}
    seen = [rng.choice(pos), rng.choice(neg)]  # the usual prior knowledge: one relevant and one irrelevant record
    left = [i for i in X if i not in seen]
    run_of_excl, stop_at, found = 0, None, []
    while left:
        clf = Logistic(epochs=10).fit([X[i] for i in seen], [1 if truth[i] == "include" else 0 for i in seen])
        left.sort(key=lambda i: -clf.score(X[i]))
        for i in left[:step]:
            seen.append(i)
            if truth[i] == "include":
                found.append(len(seen))
                run_of_excl = 0
            else:
                run_of_excl += 1
            if stop_at is None and run_of_excl >= stop_after:
                stop_at = len(seen)
        left = left[step:]
    n, npos = len(seen), len(pos)
    k95 = math.ceil(0.95 * npos)
    hits = sorted(seen.index(p) + 1 for p in pos)
    at95 = hits[k95 - 1]
    stop_at = stop_at or n
    screened = set(seen[:stop_at])
    pred = {r["id"]: ("include" if r["id"] in screened and truth.get(r["id"]) == "include" else "exclude") for r in test}
    return pred, {"records": n, "relevant": npos, "screened_at_95_recall": at95,
                  "wss_at_95": round((n - at95) / n - 0.05, 4), "stopped_at": stop_at,
                  "recall_at_stop": round(sum(1 for p in pos if p in screened) / npos, 4)}


def run(args):
    store = common.store_from(args)
    dev = store.get_json("queues/dev-sample/records.json", [])
    test = store.get_json("queues/test-sample/records.json", [])
    dev_truth, _ = common.study.truth_of(store, "dev-sample")
    test_truth, _ = common.study.truth_of(store, "test-sample")
    if not dev_truth or not test:
        raise SystemExit("the development sample must be reconciled and the test sample loaded")
    with common.Job(store, "baselines", "baselines", vars(args)) as job:
        for mid, name in (("baseline-tfidf-lr", "TF-IDF logistic regression"), ("baseline-active-learning", "Active-learning simulation")):
            if not common.get_item(store, "models", mid):
                common.put_item(store, "models", mid, {"name": name, "version_id": "pipeline/baselines.py", "kind": "baseline",
                                                       "api": "none", "settings": "seed 20261212"})
        pred, thr = tfidf_lr(dev, dev_truth, test)
        _save_run(store, "baseline-tfidf-lr", pred, f"trained on {len(dev_truth)} development records; threshold {thr:.4f}")
        pred2, info = active_learning(test, test_truth)
        _save_run(store, "baseline-active-learning", pred2, "; ".join(f"{k} {v}" for k, v in info.items()))
        common.save_state(store, "baselines", {"tfidf_threshold": thr, "active_learning": info, "made": common.study.now()})
        job.rec["summary"] = f"TF-IDF threshold {thr:.3f}; active learning {info}"
        common.say(job.rec["summary"])


def _save_run(store, mid, pred, note):
    rid = f"s6-{mid}"
    common.put_item(store, "model_runs", rid, {"strategy": "s6", "model": mid, "repeat": "1", "status": "done",
                                               "records_screened": len(pred), "cost_usd": 0, "note": note})
    common.study.put_run_outputs(store, common.USER, rid, {"screening": pred})
