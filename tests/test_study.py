"""The study layer: plan, registries, split, lock, outcomes and extraction queues."""
import json
import os

import pytest

from backend import app, study
from backend.store import LocalStore

ROOT = os.path.join(os.path.dirname(__file__), "..")
A = {"sub": "a", "email": "a@x", "researcher": True}
B = {"sub": "b", "email": "b@x", "researcher": True}
C = {"sub": "c", "email": "c@x", "researcher": True}


def qcfg(q):
    return json.load(open(os.path.join(ROOT, "queues", q, "queue.json"), encoding="utf-8"))


@pytest.fixture
def store(tmp_path):
    s = LocalStore(tmp_path)
    recs = [{"id": f"dr-{i}", "title": f"Review {i}", "abstract": "x", "doi": f"10.1/r{i}", "meta": {"openalex_id": f"W100{i}"}}
            for i in range(6)]
    s.put_json("queues/domain-reviews/queue.json", qcfg("domain-reviews"))
    s.put_json("queues/domain-reviews/records.json", recs)
    for q in ("known-items", "test-sample", "dev-sample", "extraction-reference"):
        s.put_json(f"queues/{q}/queue.json", qcfg(q))
        s.put_json(f"queues/{q}/records.json", [])
    return s


def call(store, user, method, path, body=None):
    return app.dispatch(store, user, method, path, {}, body or {})


def final(store, q, rid, dec, primary=None, fields=None):
    store.put_json(f"queues/{q}/final/{rid}.json", {"decision": dec, "fields": fields or {"primary": primary}, "note": "", "by": "a@x"})


def test_plan_starts_empty_and_counts_steps(store):
    p = call(store, B, "GET", "/api/study/plan")
    assert p["done_steps"] == 0 and p["counted_steps"] > 15
    dom = next(s for s in p["steps"] if s["id"] == "domain")
    assert dom["total"] == 6 and dom["status"] == "not started"
    assert any(x["section"] == "4.2" and not x["ready"] for x in p["paper"])


def test_settings_researchers_only_and_typed(store):
    with pytest.raises(app.HttpError) as e:
        call(store, {"sub": "n", "email": "n@x"}, "PUT", "/api/study/settings", {"cost_cap_usd": "100"})
    assert e.value.status == 403
    call(store, A, "PUT", "/api/study/settings", {"pool_size": "120000"})
    s = call(store, B, "GET", "/api/study/settings")
    assert s["pool_size"] == 120000
    store.put_json("study/researchers.json", [{"email": "a@x"}, {"email": "b@x", "status": "FORCE_CHANGE_PASSWORD"}])
    p = call(store, B, "GET", "/api/study/plan")
    scr = next(x for x in p["steps"] if x["id"] == "screener")
    assert scr["status"] == "done" and "b@x (invited, not signed in yet)" in scr["detail"]
    cap = next(x for x in p["steps"] if x["id"] == "cap")
    assert [f["name"] for f in cap["facts"]] == ["cost_cap_usd"]
    assert not any("register" in x["id"] for x in p["steps"])
    with pytest.raises(app.HttpError):
        call(store, A, "PUT", "/api/study/settings", {"submitted_date": "12 Dec"})


def test_plan_matches_the_timeline_and_estimates_costs(store):
    from backend import plan_spec
    p = call(store, B, "GET", "/api/study/plan")
    assert [x["id"] for x in p["steps"]] == plan_spec.ITEM_IDS
    by = {x["id"]: x for x in p["steps"]}
    for x in p["steps"]:
        assert set(x["actors"]) <= {"human", "script", "ai"} and x["end"] > x["start"]
        assert all(by[a]["end"] <= x["start"] for a in x["after"])
        assert ("ai" in x["actors"]) == bool(x.get("cost")), x["id"]
    assert by["screen"]["cost"]["high"] > by["synthesis"]["cost"]["high"]
    # costs follow the pool size recorded in Study facts
    call(store, A, "PUT", "/api/study/settings", {"pool_size": "300000"})
    p2 = call(store, B, "GET", "/api/study/plan")
    assert p2["cost_total"]["high"] > p["cost_total"]["high"]
    assert p["critical_path"][-1] == "submit"


def test_registry_permissions_and_validation(store):
    with pytest.raises(app.HttpError) as e:
        call(store, {"sub": "n", "email": "n@x"}, "PUT", "/api/study/c/models/new", {"name": "M", "version_id": "v1", "kind": "open"})
    assert e.value.status == 403
    m = call(store, A, "PUT", "/api/study/c/models/new", {"name": "M", "version_id": "v1", "kind": "open"})
    with pytest.raises(app.HttpError) as e:
        call(store, A, "PUT", "/api/study/c/models/new", {"name": "M", "version_id": "v1", "kind": "mystery"})
    assert e.value.status == 400
    # any researcher nominates and edits; the author stays recorded
    n = call(store, B, "PUT", "/api/study/c/nominations/new", {"doi": "10.1/x", "title": "T", "stage": "CHEM"})
    assert call(store, C, "PUT", f"/api/study/c/nominations/{n['id']}", {"doi": "10.1/x", "title": "T2", "stage": "CHEM"})["by"] == "b@x"
    call(store, A, "PUT", f"/api/study/c/nominations/{n['id']}", {"doi": "10.1/x", "title": "T", "stage": "CHEM", "status": "added"})
    # a run must point to an existing model
    with pytest.raises(app.HttpError):
        call(store, A, "PUT", "/api/study/c/model_runs/new", {"strategy": "s1", "model": "nope", "repeat": "1", "status": "planned"})
    r = call(store, A, "PUT", "/api/study/c/model_runs/new", {"strategy": "s1", "model": m["id"], "repeat": "1", "status": "planned"})
    assert len(call(store, B, "GET", "/api/study/c/model_runs")) == 1 and r["by"] == "a@x"


def test_frozen_prompt_is_hashed_and_immutable(store):
    p = call(store, A, "PUT", "/api/study/c/prompt_versions/new", {"version": "1.0", "text": "abc", "date": "2026-12-20", "frozen": True})
    import hashlib
    assert p["sha256"] == hashlib.sha256(b"abc").hexdigest()
    with pytest.raises(app.HttpError) as e:
        call(store, A, "PUT", f"/api/study/c/prompt_versions/{p['id']}", {"version": "1.0", "text": "abd", "date": "2026-12-20"})
    assert e.value.status == 409


def test_split_needs_all_reconciled_then_draws_once(store):
    with pytest.raises(app.HttpError) as e:
        call(store, A, "PUT", "/api/study/split", {"seed": 7})
    assert e.value.status == 409
    for i, st in enumerate(["CHEM", "CHEM", "CHEM", "BIO", "THERMO", None]):
        final(store, "domain-reviews", f"dr-{i}", "include" if st else "exclude", st)
    sp = call(store, A, "PUT", "/api/study/split", {"seed": 7})
    assert len(sp["stages"]["CHEM"]["seed"]) == 1 and len(sp["stages"]["CHEM"]["evaluation"]) == 2
    assert sp["stages"]["BIO"] == {"seed": [], "evaluation": ["dr-3"]}  # a single review stays for evaluation
    assert "dr-5" not in json.dumps(sp["stages"])
    with pytest.raises(app.HttpError):
        call(store, A, "PUT", "/api/study/split", {"seed": 8})
    # the same seed gives the same split
    s2 = LocalStore(store.root + "-2")
    for k in store.list_keys("queues/"):
        s2.put_json(k, store.get_json(k))
    s2.delete("study/split.json")
    assert call(s2, A, "PUT", "/api/study/split", {"seed": 7})["stages"] == sp["stages"]


def test_lock_blocks_human_decisions(store):
    lk = call(store, A, "PUT", "/api/study/locks/reference", {})
    assert len(lk["sha256"]) == 64 and set(lk["queues"]) == set(study.REFERENCE_QUEUES)
    with pytest.raises(app.HttpError) as e:
        call(store, B, "PUT", "/api/queues/domain-reviews/records/dr-0/decision",
             {"decision": "exclude", "fields": {}})
    assert e.value.status == 409
    with pytest.raises(app.HttpError):
        call(store, A, "PUT", "/api/study/locks/reference", {})
    assert any(q["id"] == "domain-reviews" and q["locked"] for q in call(store, B, "GET", "/api/queues"))


def test_confusion_and_cost_weighted_mcc():
    c = study.confusion({"a": "include", "b": "include", "c": "exclude", "d": "exclude"},
                        {"a": "include", "b": "exclude", "c": "include", "d": "exclude", "e": "include"})
    assert (c["tp"], c["fp"], c["fn"], c["tn"], c["n"]) == (1, 1, 1, 1, 4)
    assert c["sensitivity"]["value"] == 0.5 and c["mcc"] == 0.0
    assert c["mcc_cost_weighted"] == study.mcc(1, 1, 10, 1)


def test_outcomes_from_run_outputs(store):
    # test sample: 3 records with reconciled labels
    store.put_json("queues/test-sample/records.json", [{"id": f"ts-{i}", "title": "t"} for i in range(3)])
    for rid, d in (("ts-0", "include"), ("ts-1", "exclude"), ("ts-2", "unsure")):
        final(store, "test-sample", rid, d)
    # known studies: two included, one in each stage
    store.put_json("queues/known-items/records.json", [{"id": "ki-1", "title": "k", "meta": {"openalex_id": "W1"}},
                                                      {"id": "ki-2", "title": "k", "doi": "10.5/abc"}])
    final(store, "known-items", "ki-1", "include", "CHEM")
    final(store, "known-items", "ki-2", "include", "BIO")
    m = call(store, A, "PUT", "/api/study/c/models/new", {"name": "M", "version_id": "v1", "kind": "open"})
    runs = [call(store, A, "PUT", "/api/study/c/model_runs/new", {"strategy": "s1", "model": m["id"], "repeat": str(k), "status": "done"})
            for k in (1, 2)]
    call(store, A, "PUT", f"/api/study/c/model_runs/{runs[0]['id']}/outputs",
         {"screening": {"ts-0": "include", "ts-1": "include"}, "included": ["https://openalex.org/W1", "doi:10.5/ABC"]})
    call(store, A, "PUT", f"/api/study/c/model_runs/{runs[1]['id']}/outputs",
         {"screening": {"ts-0": "include", "ts-1": "exclude"}, "included": ["W1"]})
    o = call(store, A, "GET", "/api/study/outcomes")
    assert o["test_sample"] == {"labelled": 2, "unsure_left_out": 1, "include": 1}
    v0 = next(v for v in o["validity"] if v["run"] == runs[0]["id"])
    assert (v0["tp"], v0["fp"]) == (1, 1)
    assert o["known"]["total"] == 2
    r0 = next(x for x in o["recall_runs"] if x["run"] == runs[0]["id"])
    assert r0["overall"]["value"] == 1.0
    r1 = next(x for x in o["recall_runs"] if x["run"] == runs[1]["id"])
    assert r1["by_stage"]["CHEM"]["value"] == 1.0 and r1["by_stage"]["BIO"]["value"] == 0.0
    rep = o["repeatability"][0]
    assert rep["common_records"] == 2 and rep["changed"]["k"] == 1 and rep["jaccard_mean"] == 0.5
    with pytest.raises(app.HttpError):
        call(store, {"sub": "n", "email": "n@x"}, "GET", "/api/study/outcomes")


def test_search_ids_feed_recall(store):
    store.put_json("queues/known-items/records.json", [{"id": "ki-1", "title": "k", "meta": {"openalex_id": "W1"}}])
    final(store, "known-items", "ki-1", "include", "USE")
    s = call(store, A, "PUT", "/api/study/c/search_runs/new", {"strategy": "s4", "query": "seeds", "run_date": "2026-12-20"})
    r = call(store, A, "PUT", f"/api/study/c/search_runs/{s['id']}/ids", {"ids": ["W1", "W2", "https://openalex.org/W2", "junk"]})
    assert r["n"] == 2
    o = call(store, A, "GET", "/api/study/outcomes")
    assert o["recall_searches"][0]["overall"]["value"] == 1.0
    p = call(store, B, "GET", "/api/study/plan")
    assert next(x for x in p["steps"] if x["id"] == "search")["done"] == 1


def test_extraction_queue(store):
    store.put_json("queues/extraction-reference/records.json", [{"id": "ex-001", "title": "Study"}])
    with pytest.raises(app.HttpError) as e:  # required fields
        call(store, B, "PUT", "/api/queues/extraction-reference/records/ex-001/decision",
             {"decision": "extracted", "fields": {"fuel": {"value": "FAME"}}})
    assert e.value.status == 400
    full = {f["name"]: {"value": "x", "quote": "q"} for f in qcfg("extraction-reference")["extract_fields"]}
    full["stage"] = {"value": "CHEM"}
    full["leakage"] = {"value": "low"}
    d = call(store, B, "PUT", "/api/queues/extraction-reference/records/ex-001/decision", {"decision": "extracted", "fields": full})
    assert d["fields"]["fuel"] == {"value": "x", "quote": "q"}
    bad = dict(full, leakage={"value": "maybe"})
    with pytest.raises(app.HttpError):
        call(store, C, "PUT", "/api/queues/extraction-reference/records/ex-001/decision", {"decision": "extracted", "fields": bad})
    call(store, C, "PUT", "/api/queues/extraction-reference/records/ex-001/decision", {"decision": "no_full_text", "fields": {}})
    csv = call(store, A, "GET", "/api/queues/extraction-reference/export")
    assert "x" in csv and "{" not in csv.splitlines()[1]


def test_plan_hides_decisions(store):
    store.put_json("queues/domain-reviews/decisions/b/dr-0.json", {"decision": "include", "reviewer": "b@x", "sub": "b"})
    p = json.dumps(call(store, C, "GET", "/api/study/plan"))
    assert '"include"' not in p and "b@x" not in p


def test_primary_queues_ask_about_primary_studies():
    for q in ("known-items", "test-sample", "dev-sample"):
        t = qcfg(q)["tree"]
        assert "primary research" in t["inclusion"][0]["q"]
        assert "review" not in t["inclusion"][1]["q"]


def test_stratified_draw():
    import random
    from scripts.build_reference_queues import stratified
    strata = {"s1": {f"W{i}" for i in range(10)}, "s2": {f"W{i}" for i in range(5, 300)}, "s3": {"W900"}}
    out, w = stratified(strata, 30, random.Random(1), exclude={"W0"})
    ids = [x for x, _ in out]
    assert len(ids) == len(set(ids)) == 30 and "W0" not in ids
    assert sum(1 for _, s in out if s == "s3") == 1
    assert w["s3"] == 1.0
