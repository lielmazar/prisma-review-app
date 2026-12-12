import pytest

from backend import app, stats
from backend.store import LocalStore

CFG = {
    "title": "Test queue",
    "options": [{"value": "include", "label": "Include", "key": "i"},
                {"value": "exclude", "label": "Exclude", "key": "e"},
                {"value": "unsure", "label": "Unsure", "key": "u"}],
    "fields": {"stage": {"type": "multi", "label": "Stage", "options": ["TC", "BD"], "required_when": "include"}},
    "reviewers_required": 2,
}
RECS = [{"id": f"r{i}", "title": f"T{i}", "abstract": "a", "draft": {"decision": "include", "stage": "TC"}}
        for i in range(4)]
A = {"sub": "a", "email": "a@x", "admin": True, "reviewer": True}
B = {"sub": "b", "email": "b@x", "admin": False, "reviewer": True}


@pytest.fixture
def store(tmp_path):
    s = LocalStore(tmp_path)
    s.put_json("queues/q1/queue.json", CFG)
    s.put_json("queues/q1/records.json", RECS)
    return s


def call(store, user, method, path, query=None, body=None):
    return app.dispatch(store, user, method, path, query or {}, body or {})


def decide(store, user, rid, dec, stage=("TC",)):
    return call(store, user, "PUT", f"/api/queues/q1/records/{rid}/decision",
                body={"decision": dec, "fields": {"stage": list(stage)}})


def test_reviewer_never_sees_draft(store):
    r = call(store, B, "GET", "/api/queues/q1/next")["record"]
    assert "draft" not in r and r["id"] == "r0"
    r = call(store, B, "GET", "/api/queues/q1/records/r1")
    assert "draft" not in r["record"] and r["mine"] is None


def test_next_skips_decided(store):
    decide(store, B, "r0", "exclude", ())
    assert call(store, B, "GET", "/api/queues/q1/next")["record"]["id"] == "r1"


def test_stage_required_for_include(store):
    with pytest.raises(app.HttpError) as e:
        decide(store, B, "r0", "include", ())
    assert e.value.status == 400


def test_reviewer_cannot_reconcile(store):
    with pytest.raises(app.HttpError) as e:
        call(store, B, "GET", "/api/queues/q1/reconcile")
    assert e.value.status == 403


def test_admin_blind_until_own_decision(store):
    decide(store, B, "r0", "include")
    # only one decision: nothing to reconcile
    assert call(store, A, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"] == []
    decide(store, A, "r0", "exclude", ())
    items = call(store, A, "GET", "/api/queues/q1/reconcile")["items"]
    assert [i["record"]["id"] for i in items] == ["r0"] and items[0]["status"] == "disagree"
    assert "draft" not in items[0]


def test_final_locks_record(store):
    decide(store, B, "r0", "include")
    decide(store, A, "r0", "include")
    call(store, A, "PUT", "/api/queues/q1/records/r0/final", body={"decision": "include", "fields": {"stage": ["TC"]}})
    with pytest.raises(app.HttpError) as e:
        decide(store, B, "r0", "exclude", ())
    assert e.value.status == 409


def test_final_needs_all_reviewers(store):
    decide(store, B, "r1", "include")
    with pytest.raises(app.HttpError) as e:
        call(store, A, "PUT", "/api/queues/q1/records/r1/final", body={"decision": "include", "fields": {"stage": ["TC"]}})
    assert e.value.status == 409


def test_stats_and_export(store):
    for rid, a, b in [("r0", "include", "include"), ("r1", "exclude", "exclude"),
                      ("r2", "include", "exclude"), ("r3", "exclude", "exclude")]:
        decide(store, A, rid, a, ("TC",) if a == "include" else ())
        decide(store, B, rid, b, ("TC",) if b == "include" else ())
    s = call(store, A, "GET", "/api/queues/q1/stats")
    assert s["pairwise_cohen"][0]["agreement"] == 0.75
    assert s["fleiss_humans"]["n"] == 4 and s["fleiss_all_raters"]["n"] == 4
    csv_text = call(store, A, "GET", "/api/queues/q1/export")
    assert csv_text.splitlines()[0].startswith("id,title,doi")
    assert len(csv_text.strip().splitlines()) == 5


def test_bad_ids_rejected(store):
    with pytest.raises(app.HttpError):
        call(store, B, "GET", "/api/queues/q1/records/..%2Fx")
    with pytest.raises(app.HttpError):
        call(store, B, "GET", "/api/queues/Q!/next")


def test_cohen_known_value():
    # textbook example: 2x2 table [[20,5],[10,15]] -> po=0.7, pe=0.5, kappa=0.4
    a = ["y"] * 25 + ["n"] * 25
    b = ["y"] * 20 + ["n"] * 5 + ["y"] * 10 + ["n"] * 15
    assert stats.cohen(a, b)["kappa"] == 0.4


def test_fleiss_perfect():
    assert stats.fleiss([["y", "y"], ["n", "n"]])["kappa"] == 1.0


def test_lambda_handler_claims(store, monkeypatch):
    monkeypatch.setattr(app, "_store", store)
    ev = {"rawPath": "/api/me", "requestContext": {"http": {"method": "GET"},
          "authorizer": {"jwt": {"claims": {"sub": "x", "email": "x@y", "cognito:groups": "[admins reviewers]"}}}}}
    r = app.handler(ev, None)
    assert r["statusCode"] == 200 and '"admin": true' in r["body"]


def test_guide_returned_with_queue(store):
    assert call(store, B, "GET", "/api/queues/q1")["guide"] is None
    store.put_json("queues/q1/guide.json", {"title": "G", "cards": [{"id": "a", "title": "A", "body": "x"}]})
    assert call(store, B, "GET", "/api/queues/q1")["guide"]["cards"][0]["id"] == "a"


def test_shipped_guides_are_valid():
    import glob
    import json
    for f in glob.glob("guides/*/guide.json"):
        g = json.load(open(f, encoding="utf-8"))
        ids = [c["id"] for c in g["cards"]]
        assert len(ids) == len(set(ids)) and all(c["title"] and c["body"] for c in g["cards"])


AI = {"decision": "include", "fields": {"stage": ["TC"]}, "note": "draft", "reviewer": "Claude (AI rater)",
      "sub": "ai-claude", "ai": True, "ts": "2026-12-12T00:00:00Z"}


def test_ai_rater_never_completes_a_record(store):
    store.put_json("queues/q1/decisions/ai-claude/r0.json", AI)
    decide(store, A, "r0", "exclude", ())
    # one human + Claude is not complete when two humans are required
    assert call(store, A, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"] == []
    with pytest.raises(app.HttpError) as e:
        call(store, A, "PUT", "/api/queues/q1/records/r0/final", body={"decision": "exclude", "fields": {}})
    assert e.value.status == 409


def test_ai_rater_shown_at_reconcile_and_in_stats(store):
    store.put_json("queues/q1/decisions/ai-claude/r0.json", AI)
    decide(store, A, "r0", "exclude", ())
    decide(store, B, "r0", "exclude", ())
    it = call(store, A, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"][0]
    assert it["status"] == "agree" and it["ai_disagrees"] is True
    assert it["decisions"][-1]["sub"] == "ai-claude"
    s = call(store, A, "GET", "/api/queues/q1/stats")
    assert s["ai_raters"] == ["Claude (AI rater)"]
    assert sum(p["involves_ai"] for p in s["pairwise_cohen"]) == 2
    assert s["fleiss_humans"]["raters"] == 2 and s["fleiss_all_raters"]["raters"] == 3


def test_reviewer_never_sees_ai_decision(store):
    store.put_json("queues/q1/decisions/ai-claude/r0.json", AI)
    r = call(store, B, "GET", "/api/queues/q1/records/r0")
    assert r["mine"] is None and "ai" not in str(r["record"])


def test_load_ai_decisions_script(store, tmp_path):
    import subprocess, sys, json as _j
    qdir = tmp_path / "q1"; qdir.mkdir()
    (qdir / "records.json").write_text(_j.dumps(RECS))
    out = subprocess.run([sys.executable, "scripts/load_ai_decisions.py", str(qdir), "--local", str(store.root)],
                         capture_output=True, text=True)
    assert "4 decisions written" in out.stdout, out.stderr
    d = store.get_json("queues/q1/decisions/ai-claude/r2.json")
    assert d["decision"] == "include" and d["fields"]["stage"] == ["TC"] and d["ai"] is True


# ---------- decision tree ----------
import json as _json

from backend import tree as dtree

TREE_CFG = _json.load(open("queues/domain-reviews/queue.json", encoding="utf-8"))
INC = {"I1": "yes", "I2": "yes", "I3": "yes", "I4": "no"}


@pytest.fixture
def tstore(tmp_path):
    s = LocalStore(tmp_path)
    s.put_json("queues/q1/queue.json", TREE_CFG)
    s.put_json("queues/q1/records.json", RECS)
    return s


def tdecide(store, user, rid, dec, path, primary=None, other=()):
    return call(store, user, "PUT", f"/api/queues/q1/records/{rid}/decision",
                body={"decision": dec, "path": path, "fields": {"primary": primary, "stage": list(other)}})


def test_shipped_tree_is_valid():
    dtree.check(TREE_CFG["tree"], TREE_CFG["fields"]["primary"]["options"])


@pytest.mark.parametrize("path,want", [
    ({"I1": "no"}, ("exclude", None)),
    ({"I1": "yes", "I2": "unclear"}, ("unsure", None)),
    ({"I1": "yes", "I2": "yes", "I3": "yes", "I4": "yes"}, ("exclude", None)),
    ({**INC, "S1": "yes"}, ("include", "BROAD")),
    ({**INC, "S1": "no", "S2": "no", "S3": "no", "S4": "no", "S5": "yes"}, ("include", "CHEM")),
    ({**INC, "S1": "no", "S2": "no", "S3": "no", "S4": "no", "S5": "no", "S6": "no"}, ("include", "THERMO")),
])
def test_tree_outcomes(path, want):
    r = dtree.evaluate(TREE_CFG["tree"], path)
    assert (r["decision"], r["primary"]) == want


def test_tree_drops_answers_off_the_route():
    r = dtree.evaluate(TREE_CFG["tree"], {"I1": "no", "I2": "yes", "S1": "yes"})
    assert r["path"] == {"I1": "no"}


def test_tree_incomplete_path_rejected():
    with pytest.raises(dtree.TreeError):
        dtree.evaluate(TREE_CFG["tree"], {**INC, "S1": "no"})


def test_decision_must_match_tree(tstore):
    with pytest.raises(app.HttpError) as e:
        tdecide(tstore, B, "r0", "include", {"I1": "no"})
    assert e.value.status == 400
    with pytest.raises(app.HttpError) as e:  # tree says BROAD
        tdecide(tstore, B, "r0", "include", {**INC, "S1": "yes"}, "USE")
    assert e.value.status == 400
    tdecide(tstore, B, "r0", "include", {**INC, "S1": "no", "S2": "yes"}, "USE", ["PROP"])
    d = tstore.get_json("queues/q1/decisions/b/r0.json")
    assert d["path"]["S2"] == "yes" and d["fields"] == {"primary": "USE", "stage": ["PROP"]}


def test_manual_decision_without_tree_still_needs_primary(tstore):
    with pytest.raises(app.HttpError):
        call(tstore, B, "PUT", "/api/queues/q1/records/r0/decision", body={"decision": "include", "fields": {}})
    call(tstore, B, "PUT", "/api/queues/q1/records/r0/decision",
         body={"decision": "include", "fields": {"primary": "SYS"}, "note": "tree does not fit"})
    assert tstore.get_json("queues/q1/decisions/b/r0.json")["path"] is None


def test_stats_by_question(tstore):
    tdecide(tstore, A, "r0", "exclude", {"I1": "no"})
    tdecide(tstore, B, "r0", "exclude", {"I1": "no"})
    tdecide(tstore, A, "r1", "include", {**INC, "S1": "yes"}, "BROAD")
    tdecide(tstore, B, "r1", "include", {**INC, "S1": "no", "S2": "yes"}, "USE")
    s = call(tstore, A, "GET", "/api/queues/q1/stats")
    i1 = next(r for r in s["by_question"] if r["question"] == "I1")
    s1 = next(r for r in s["by_question"] if r["question"] == "S1")
    prim = next(r for r in s["by_question"] if r["question"] == "primary stage")
    assert i1["n"] == 2 and s1["n"] == 1 and s1["agreement"] == 0 and prim["n"] == 1
    csv_text = call(tstore, A, "GET", "/api/queues/q1/export")
    assert "a@x:path" in str(csv_text) and "I1=yes" in str(csv_text)


def test_load_ai_decisions_with_tree(tstore, tmp_path):
    import subprocess, sys
    qdir = tmp_path / "q1"; qdir.mkdir()
    recs = [{"id": "r0", "title": "T", "draft": {"decision": "include", "primary": "CHEM", "stage": "SYS",
             "path": {**INC, "S1": "no", "S2": "no", "S3": "no", "S4": "no", "S5": "yes"}, "note": "n"}},
            {"id": "r1", "title": "T", "draft": {"decision": "unsure", "primary": None, "stage": "",
             "path": {"I1": "yes", "I2": "unclear"}, "note": "n"}}]
    (qdir / "records.json").write_text(_json.dumps(recs))
    out = subprocess.run([sys.executable, "scripts/load_ai_decisions.py", str(qdir), "--local", str(tstore.root)],
                         capture_output=True, text=True)
    assert "2 decisions written" in out.stdout, out.stderr
    d = tstore.get_json("queues/q1/decisions/ai-claude/r0.json")
    assert d["fields"] == {"stage": ["SYS"], "primary": "CHEM"} and d["path"]["S5"] == "yes"
