"""Export the outcomes for the paper: the app's outcome computation plus bootstrap 95 % intervals (1,000
resamples of the test sample, fixed seed) for sensitivity, specificity and MCC of each run, as JSON in the data
bucket (study/exports/) and as CSV tables in a local folder."""
import csv
import os
import random
import time

from pipeline import common
from backend import study


def bootstrap(pred, truth, n=1000, seed=20261212):
    ids = [i for i in truth if i in pred]
    if not ids:
        return {}
    rng = random.Random(seed)
    vals = {"sensitivity": [], "specificity": [], "mcc": [], "mcc_cost_weighted": []}
    for _ in range(n):
        smp = [rng.choice(ids) for _ in ids]
        tp = fp = fn = tn = 0
        for i in smp:
            t, p = truth[i], pred[i]
            tp += t == "include" and p == "include"
            fn += t == "include" and p == "exclude"
            fp += t == "exclude" and p == "include"
            tn += t == "exclude" and p == "exclude"
        if tp + fn:
            vals["sensitivity"].append(tp / (tp + fn))
        if tn + fp:
            vals["specificity"].append(tn / (tn + fp))
        for k, f in (("mcc", fn), ("mcc_cost_weighted", study.FN_WEIGHT * fn)):
            v = study.mcc(tp, fp, f, tn)
            if v is not None:
                vals[k].append(v)
    q = lambda xs: [round(sorted(xs)[int(0.025 * len(xs))], 4), round(sorted(xs)[min(len(xs) - 1, int(0.975 * len(xs)))], 4)] if xs else None
    return {k: q(v) for k, v in vals.items()}


def run(args):
    store = common.store_from(args)
    with common.Job(store, "outcomes", "export", vars(args)) as job:
        res = study.outcomes(store, common.USER)
        truth, _ = study.truth_of(store, study.TEST_Q)
        for v in res["validity"]:
            out = store.get_json(f"study/c/model_runs/{v['run']}.out.json") or {}
            v["bootstrap95"] = bootstrap(out.get("screening") or {}, truth, n=args.resamples)
        ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        res["exported"] = ts
        store.put_json(f"study/exports/{ts}.json", res)
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "validity.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["run", "model kind", "n", "TP", "FP", "FN", "TN", "sensitivity", "sens 95% (Wilson)", "sens 95% (bootstrap)",
                        "specificity", "MCC", "MCC 95% (bootstrap)", "cost-weighted MCC"])
            for v in res["validity"]:
                b = v.get("bootstrap95") or {}
                w.writerow([v["label"], v.get("model_kind"), v["n"], v["tp"], v["fp"], v["fn"], v["tn"], v["sensitivity"]["value"],
                            v["sensitivity"]["ci95"], b.get("sensitivity"), v["specificity"]["value"], v["mcc"], b.get("mcc"), v["mcc_cost_weighted"]])
        with open(os.path.join(args.out, "repeatability.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["strategy", "model", "repeats", "common records", "Fleiss kappa", "changed share", "mean Jaccard"])
            for r in res["repeatability"]:
                w.writerow([r["strategy"], r["model"], r["repeats"], r["common_records"], r["fleiss"], r["changed"]["value"], r["jaccard_mean"]])
        with open(os.path.join(args.out, "recall.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["run", "recall", "95% CI"] + sorted(res["known"]["by_stage"]))
            for r in res["recall_runs"]:
                w.writerow([r["label"], r["overall"]["value"], r["overall"]["ci95"]] + [r["by_stage"][s]["value"] for s in sorted(res["known"]["by_stage"])])
        job.rec["summary"] = f"export {ts}: {len(res['validity'])} runs scored; CSV tables in {args.out}"
        common.say(job.rec["summary"])
