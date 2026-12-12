"""Automatic runs, the protocol and the researchers' MCP endpoint."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["AUTO_LOCK_WAIT"] = "0"
from backend import app, auto, oauth, protocol, research_mcp, study  # noqa: E402
from backend.store import LocalStore  # noqa: E402

R = {"sub": "a", "email": "a@x", "researcher": True}


class FakeRunner:
    def __init__(self):
        self.started, self.status_of, self.n = [], {}, 0

    def start(self, item, argv):
        self.n += 1
        bid = f"b{self.n}"
        self.started.append((item, argv, bid))
        self.status_of[bid] = {"status": "running", "finished": None}
        return bid

    def status(self, ids):
        return {i: self.status_of[i] for i in ids}

    def end(self, argv, status="succeeded"):
        bid = next(b for _, a, b in reversed(self.started) if a == argv)
        self.status_of[bid] = {"status": status, "finished": auto.iso()}


@pytest.fixture
def store(tmp_path):
    return LocalStore(str(tmp_path))


def started_argv(r):
    return [a for _, a, _ in r.started]


def test_auto_runs_what_is_ready_and_nothing_twice(store, monkeypatch):
    r = FakeRunner()
    out = auto.tick(store, r)
    assert started_argv(r) == [["check"]]
    rows = {x["key"]: x for x in out["tasks"]}
    assert rows["search-strategy-s1"]["state"] == "waiting" and "Write the Boolean" in rows["search-strategy-s1"]["why"]
    auto.tick(store, r)
    assert started_argv(r) == [["check"]]  # still running: not started again

    # the check ends; the connectors work, the queries are written, the split is drawn: the searches start
    r.end(["check"])
    store.put_json("study/connectors.json", {"checked": "2026-12-12", "results": {k: {"ok": True, "detail": ""} for k in "abcd"}})
    store.put_json("study/split.json", {"seed": 1, "drawn": "2026-12-12T00:00:00Z", "stages": {}})
    for k in ("query_s1", "query_s2", "query_s6"):
        study.put_item(store, R, "prompt_versions", "new", {"kind": k, "version": "v1", "text": f"filter=x:{k}", "date": "2026-12-12"})
    out = auto.tick(store, r)
    assert started_argv(r)[1:] == [["known-items"], ["search", "--strategy", "s1"], ["search", "--strategy", "s2"]]
    rows = {x["key"]: x for x in out["tasks"]}
    assert rows["check"]["state"] == "done" and rows["search-strategy-s4"]["state"] == "due"  # three builds at most

    # a failure is retried after half an hour, not before
    r.end(["search", "--strategy", "s1"], "failed")
    out = auto.tick(store, r)
    rows = {x["key"]: x for x in out["tasks"]}
    assert rows["search-strategy-s1"]["state"] == "failed" and started_argv(r)[-1] == ["search", "--strategy", "s4"]
    t0 = auto.now_ts()
    monkeypatch.setattr(auto, "now_ts", lambda: t0 + 31 * 60)
    r.end(["search", "--strategy", "s2"])
    auto.tick(store, r)
    assert started_argv(r)[-1] == ["search", "--strategy", "s1"]


def test_ai_steps_wait_for_the_cost_cap(store):
    r = FakeRunner()
    store.put_json("study/split.json", {"seed": 1, "drawn": "2026-12-12T00:00:00Z", "stages": {}})
    study.put_item(store, R, "models", "m1", {"name": "M", "version_id": "v1", "kind": "proprietary", "api": "fake"})
    study.put_item(store, R, "models", "m2", {"name": "O", "version_id": "v2", "kind": "open", "api": "fake"})
    out = auto.tick(store, r)
    rows = {x["key"]: x for x in out["tasks"]}
    assert rows["search-strategy-s5-model-m1"]["state"] == "waiting" and "cost cap" in rows["search-strategy-s5-model-m1"]["why"]
    study.put_settings(store, R, {"cost_cap_usd": 100})
    r.end(["check"])
    auto.tick(store, r)
    assert ["search", "--strategy", "s5", "--model", "m1"] in started_argv(r)


def test_split_is_drawn_in_place_when_the_reviews_are_reconciled(store):
    q = study.DOMAIN_Q
    store.put_json(f"queues/{q}/queue.json", {"title": "Domain reviews", "reviewers_required": 2, "tree_field": "primary"})
    store.put_json(f"queues/{q}/records.json", [{"id": f"d{i}", "title": "t"} for i in range(4)])
    r = FakeRunner()
    auto.tick(store, r)
    assert not store.get_json("study/split.json")
    for i in range(4):
        for sub in ("a", "b"):
            store.put_json(f"queues/{q}/decisions/{sub}/d{i}.json", {"decision": "include", "reviewer": sub})
        store.put_json(f"queues/{q}/final/d{i}.json", {"decision": "include", "fields": {"primary": "CHEM"}})
    out = auto.tick(store, r)
    sp = store.get_json("study/split.json")
    assert sp["seed"] == auto.SPLIT_SEED and len(sp["stages"]["CHEM"]["seed"]) == 2
    assert {x["key"]: x for x in out["tasks"]}["split"]["state"] == "succeeded"
    assert {x["key"]: x for x in auto.tick(store, r)["tasks"]}["split"]["state"] == "done"


def test_run_now_and_state_endpoint(store):
    r = FakeRunner()
    app.RUNNER = r
    try:
        led = app.dispatch(store, R, "PUT", "/api/auto/enrich/run", {}, {})
        assert led["runs"][-1]["by"] == "a@x" and started_argv(r) == [["enrich"]]
        with pytest.raises(app.HttpError) as e:
            app.dispatch(store, R, "PUT", "/api/auto/enrich/run", {}, {})
        assert e.value.status == 409
        with pytest.raises(app.HttpError) as e:
            app.dispatch(store, {"sub": "n", "email": "n@x"}, "PUT", "/api/auto/samples/run", {}, {})
        assert e.value.status == 403
        auto.tick(store, r)
        st = app.dispatch(store, R, "GET", "/api/auto", {}, {})
        assert {x["key"]: x for x in st["tasks"]}["enrich"]["state"] == "running"
    finally:
        app.RUNNER = None


def test_scheduled_event_runs_a_tick(store, monkeypatch):
    r = FakeRunner()
    monkeypatch.setattr(app, "_store", store)
    monkeypatch.setattr(app, "RUNNER", r)
    out = app.handler({"auto": "tick"}, None)
    assert out["started"] == ["check"]
    out = app.handler({"source": "aws.codebuild", "detail": {}}, None)
    assert out["started"] == []


# ---------------------------------------------------------------- protocol
def test_protocol_versions_conflicts_and_edits(store):
    v1 = protocol.update(store, R, {"base_version": 0, "markdown": "# Protocol\n\nScreen twice.\n", "note": "imported"})
    assert v1["version"] == 1
    with pytest.raises(study.StudyError) as e:
        protocol.update(store, R, {"base_version": 0, "markdown": "x", "note": "late"})
    assert e.value.status == 409
    with pytest.raises(study.StudyError) as e:
        protocol.update(store, R, {"base_version": 1, "edits": [{"old_text": "Nowhere", "new_text": "x"}], "note": "n"})
    assert e.value.status == 409
    with pytest.raises(study.StudyError):
        protocol.update(store, R, {"base_version": 1, "edits": [{"old_text": "Screen", "new_text": "Screen"}], "note": "n"})
    v2 = protocol.update(store, R, {"base_version": 1, "edits": [{"old_text": "twice", "new_text": "twice, blind"}], "note": "blind"})
    assert protocol.current(store)["markdown"] == "# Protocol\n\nScreen twice, blind.\n" and v2["deviation"] is None
    assert [v["version"] for v in protocol.versions(store)] == [2, 1]
    assert protocol.get_version(store, R, "1")["markdown"].endswith("twice.\n")
    # after the reference lock a change is a deviation and needs a reason and an effect
    store.put_json("study/locks/reference.json", {"name": "reference", "sha256": "0" * 64, "locked": "2026-12-12T00:00:00Z"})
    with pytest.raises(study.StudyError):
        protocol.update(store, R, {"base_version": 2, "edits": [{"old_text": "blind", "new_text": "blind and timed"}], "note": "timing"})
    v3 = protocol.update(store, R, {"base_version": 2, "edits": [{"old_text": "blind", "new_text": "blind and timed"}],
                                    "note": "timing", "reason": "workload", "effect": "none expected"})
    dev = study.items(store, "deviations")
    assert v3["deviation"] == dev[0]["id"] and dev[0]["record"] == "protocol version 3"


def test_protocol_api_routes(store):
    app.dispatch(store, R, "PUT", "/api/protocol", {}, {"base_version": 0, "markdown": "Text", "note": "first"})
    assert app.dispatch(store, R, "GET", "/api/protocol", {}, {})["markdown"] == "Text"
    assert len(app.dispatch(store, R, "GET", "/api/protocol/versions", {}, {})) == 1
    with pytest.raises(app.HttpError) as e:
        app.dispatch(store, {"sub": "n", "email": "n@x"}, "PUT", "/api/protocol", {}, {"base_version": 1, "markdown": "x", "note": "n"})
    assert e.value.status == 403


def _rpc(store, method, params=None, id_=1):
    body = json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})
    status, headers, out = research_mcp.handle_http(store, R, "POST", {"content-type": "application/json"}, body)
    return status, json.loads(out)


def test_research_mcp_reads_and_edits_the_protocol(store):
    st, out = _rpc(store, "initialize", {"protocolVersion": "2025-06-18"})
    assert st == 200 and out["result"]["serverInfo"]["name"] == "prisma-research"
    names = {t["name"] for t in _rpc(store, "tools/list")[1]["result"]["tools"]}
    assert names == {"get_protocol", "list_protocol_versions", "get_protocol_version", "update_protocol", "get_progress"}
    _, out = _rpc(store, "tools/call", {"name": "update_protocol", "arguments": {"base_version": 0, "markdown": "A b c", "note": "start"}})
    assert out["result"]["structuredContent"]["version"] == 1
    _, out = _rpc(store, "tools/call", {"name": "update_protocol", "arguments": {"base_version": 0, "markdown": "x", "note": "stale"}})
    assert out["result"]["isError"] and "newest is version 1" in out["result"]["content"][0]["text"]
    _, out = _rpc(store, "tools/call", {"name": "get_protocol", "arguments": {}})
    assert out["result"]["content"][0]["text"].startswith("Protocol version 1") and out["result"]["content"][0]["text"].endswith("A b c")
    _, out = _rpc(store, "tools/call", {"name": "get_progress", "arguments": {}})
    assert out["result"]["structuredContent"]["of"] == 33
    assert protocol.versions(store)[0]["via"] == "mcp"


def test_research_endpoint_takes_researcher_tokens_only():
    from tests.test_app import _make_token
    import time as _t
    os.environ.setdefault("MCP_CLIENT_ID", "cog-client")
    oauth._JWKS.clear()
    good = {"iss": oauth.issuer(), "token_use": "access", "client_id": os.environ["MCP_CLIENT_ID"], "exp": _t.time() + 600,
            "sub": "u1", "cognito:groups": ["ai-raters"], "username": "u1"}
    tok, jwks = _make_token(good, kid="r1")
    with pytest.raises(oauth.AuthError) as e:
        oauth.verify(tok, fetch=lambda url: jwks, group=oauth.RESEARCHER_GROUP)
    assert e.value.status == 403
    oauth._JWKS.clear()
    tok2, jwks2 = _make_token({**good, "cognito:groups": ["researchers"]}, kid="r2")
    assert oauth.verify(tok2, fetch=lambda url: jwks2, group=oauth.RESEARCHER_GROUP)["sub"] == "u1"
    assert oauth.protected_resource("https://x", "/mcp/research")["resource"] == "https://x/mcp/research"
    st, h, b = oauth.handle_http(b"k", "https://x", "GET", "/.well-known/oauth-protected-resource/mcp/research", {}, {}, "")
    assert st == 200 and json.loads(b)["resource_name"].startswith("PRISMA review")
