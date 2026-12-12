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
    assert items[0]["draft"]["decision"] == "include"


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
    assert s["fleiss"]["n"] == 4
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
