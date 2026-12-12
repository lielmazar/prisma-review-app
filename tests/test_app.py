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
A = {"sub": "a", "email": "a@x", "researcher": True}
B = {"sub": "b", "email": "b@x", "researcher": True}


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


def test_non_researcher_refused(store):
    with pytest.raises(app.HttpError) as e:
        call(store, {"sub": "n", "email": "n@x"}, "GET", "/api/queues/q1/reconcile")
    assert e.value.status == 403


def test_blind_until_record_has_its_screeners(store):
    C = {"sub": "c", "email": "c@x", "researcher": True}
    decide(store, B, "r0", "include")
    # only one decision: nobody sees it, not even a researcher who will not screen it
    assert call(store, A, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"] == []
    assert call(store, C, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"] == []
    decide(store, A, "r0", "exclude", ())
    items = call(store, C, "GET", "/api/queues/q1/reconcile")["items"]
    assert [i["record"]["id"] for i in items] == ["r0"] and items[0]["status"] == "disagree"
    assert "draft" not in items[0]
    # the record has its two screeners: no longer offered to a third, and a third decision is refused
    assert call(store, C, "GET", "/api/queues/q1/next")["record"]["id"] != "r0"
    with pytest.raises(app.HttpError) as e:
        decide(store, C, "r0", "include")
    assert e.value.status == 409
    decide(store, A, "r0", "include")  # a screener may still change their own decision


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
          "authorizer": {"jwt": {"claims": {"sub": "x", "email": "x@y", "cognito:groups": "[researchers]"}}}}}
    r = app.handler(ev, None)
    assert r["statusCode"] == 200 and '"researcher": true' in r["body"]
    ev["requestContext"]["authorizer"]["jwt"]["claims"]["cognito:groups"] = "[admins reviewers]"
    assert app.handler(ev, None)["statusCode"] == 403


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


AI = {"decision": "include", "fields": {"stage": ["TC"]}, "note": "", "reviewer": "rater-1@example.org",
      "sub": "ai-rater1", "ai": True, "ts": "2026-12-12T00:00:00Z"}


def test_ai_rater_never_completes_a_record(store):
    store.put_json("queues/q1/decisions/ai-rater1/r0.json", AI)
    decide(store, A, "r0", "exclude", ())
    # one human + an AI rater is not complete when two humans are required
    assert call(store, A, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"] == []
    with pytest.raises(app.HttpError) as e:
        call(store, A, "PUT", "/api/queues/q1/records/r0/final", body={"decision": "exclude", "fields": {}})
    assert e.value.status == 409


def test_ai_rater_shown_at_reconcile_and_in_stats(store):
    store.put_json("queues/q1/decisions/ai-rater1/r0.json", AI)
    decide(store, A, "r0", "exclude", ())
    decide(store, B, "r0", "exclude", ())
    it = call(store, A, "GET", "/api/queues/q1/reconcile", {"filter": "all"})["items"][0]
    assert it["status"] == "agree" and it["ai_disagrees"] is True
    assert it["decisions"][-1]["sub"] == "ai-rater1"
    s = call(store, A, "GET", "/api/queues/q1/stats")
    assert s["ai_raters"] == ["rater-1@example.org"]
    assert sum(p["involves_ai"] for p in s["pairwise_cohen"]) == 2
    assert s["fleiss_humans"]["raters"] == 2 and s["fleiss_all_raters"]["raters"] == 3


def test_reviewer_never_sees_ai_decision(store):
    store.put_json("queues/q1/decisions/ai-rater1/r0.json", AI)
    r = call(store, B, "GET", "/api/queues/q1/records/r0")
    assert r["mine"] is None and "ai" not in str(r["record"])


def test_design_aid_is_not_a_rating(store, tmp_path):
    import subprocess, sys
    store.put_json("queues/q1/decisions/ai-claude/r0.json", {**AI, "sub": "ai-claude"})
    out = subprocess.run([sys.executable, "scripts/park_design_aid.py", "q1", "--name", "claude", "--local", str(store.root)],
                         capture_output=True, text=True)
    assert "parked 1" in out.stdout, out.stderr
    assert store.get_json("queues/q1/decisions/ai-claude/r0.json") is None
    assert store.get_json("queues/q1/design_aid/claude/r0.json")["parked"]
    decide(store, A, "r0", "exclude", ())
    decide(store, B, "r0", "exclude", ())
    assert call(store, A, "GET", "/api/queues/q1/stats")["ai_raters"] == []


def test_ai_rater_account_refused_by_reviewer_api():
    with pytest.raises(app.HttpError) as e:
        app.user_from_claims({"sub": "x", "cognito:groups": "[ai-raters]"})
    assert e.value.status == 403


# ---------- decision tree (v2) ----------
import json as _json

from backend import tree as dtree

TREE_CFG = _json.load(open("queues/domain-reviews/queue.json", encoding="utf-8"))
RATER = _json.load(open("guides/domain-reviews/rater.json", encoding="utf-8"))
ELIG = {"Q1": "yes", "Q2": "yes", "Q3": "yes", "Q4": "yes", "Q7": "no"}
STAGE_NO = {"S1": "no", "S2": "no", "S3": "no", "S4": "no", "S5": "no"}


@pytest.fixture
def tstore(tmp_path):
    s = LocalStore(tmp_path)
    s.put_json("queues/q1/queue.json", TREE_CFG)
    s.put_json("queues/q1/records.json", RECS)
    s.put_json("queues/q1/rater.json", RATER)
    return s


def tdecide(store, user, rid, dec, path, primary=None, other=()):
    return call(store, user, "PUT", f"/api/queues/q1/records/{rid}/decision",
                body={"decision": dec, "path": path, "fields": {"primary": primary, "stage": list(other)}})


def test_shipped_tree_is_valid():
    dtree.check(TREE_CFG["tree"], TREE_CFG["fields"]["primary"]["options"], TREE_CFG["lists"])


@pytest.mark.parametrize("path,want", [
    ({"Q1": "no"}, ("exclude", None)),
    ({"Q1": "yes", "Q2": "yes", "Q3": "no"}, ("exclude", None)),
    ({"Q1": "yes", "Q2": "yes", "Q3": "yes", "Q4": "no", "Q5": "no", "Q6": "no"}, ("exclude", None)),
    ({**ELIG, "Q7": "yes"}, ("exclude", None)),
    # unclear does not stop the walk: a later certain no still excludes
    ({"Q1": "yes", "Q2": "unclear", "Q3": "no"}, ("exclude", None)),
    ({"Q1": "yes", "Q2": "unclear", "Q3": "yes", "Q4": "yes", "Q7": "no"}, ("unsure", None)),
    # a yes later in the product group settles an earlier unclear in it
    ({"Q1": "yes", "Q2": "yes", "Q3": "yes", "Q4": "unclear", "Q5": "yes", "Q7": "no", "S1": "yes"}, ("include", "BROAD")),
    ({"Q1": "yes", "Q2": "yes", "Q3": "yes", "Q4": "no", "Q5": "no", "Q6": "unclear", "Q7": "no"}, ("unsure", None)),
    ({**ELIG, **STAGE_NO, "S5": "yes"}, ("include", "CHEM")),
    ({**ELIG, **STAGE_NO, "S6": "no"}, ("include", "THERMO")),
])
def test_tree_outcomes(path, want):
    r = dtree.evaluate(TREE_CFG["tree"], path)
    assert (r["decision"], r["primary"]) == want


def test_tree_drops_answers_off_the_route():
    r = dtree.evaluate(TREE_CFG["tree"], {"Q1": "no", "Q2": "yes", "S1": "yes"})
    assert r["path"] == {"Q1": "no"}


def test_tree_incomplete_path_names_next_question():
    with pytest.raises(dtree.TreeError) as e:
        dtree.evaluate(TREE_CFG["tree"], {**ELIG, "S1": "no"})
    assert "S2" in str(e.value)


def test_decision_must_match_tree(tstore):
    with pytest.raises(app.HttpError) as e:
        tdecide(tstore, B, "r0", "include", {"Q1": "no"})
    assert e.value.status == 400
    with pytest.raises(app.HttpError) as e:  # tree says BROAD
        tdecide(tstore, B, "r0", "include", {**ELIG, "S1": "yes"}, "USE")
    assert e.value.status == 400
    tdecide(tstore, B, "r0", "include", {**ELIG, "S1": "no", "S2": "yes"}, "USE", ["PROP"])
    d = tstore.get_json("queues/q1/decisions/b/r0.json")
    assert d["path"]["S2"] == "yes" and d["fields"]["primary"] == "USE" and d["fields"]["stage"] == ["PROP"]


def test_manual_decision_without_tree_still_needs_primary(tstore):
    with pytest.raises(app.HttpError):
        call(tstore, B, "PUT", "/api/queues/q1/records/r0/decision", body={"decision": "include", "fields": {}})
    call(tstore, B, "PUT", "/api/queues/q1/records/r0/decision",
         body={"decision": "include", "fields": {"primary": "SYS"}, "note": "tree does not fit"})
    assert tstore.get_json("queues/q1/decisions/b/r0.json")["path"] is None


def test_stats_by_question(tstore):
    tdecide(tstore, A, "r0", "exclude", {"Q1": "no"})
    tdecide(tstore, B, "r0", "exclude", {"Q1": "no"})
    tdecide(tstore, A, "r1", "include", {**ELIG, "S1": "yes"}, "BROAD")
    tdecide(tstore, B, "r1", "include", {**ELIG, "S1": "no", "S2": "yes"}, "USE")
    s = call(tstore, A, "GET", "/api/queues/q1/stats")
    q1 = next(r for r in s["by_question"] if r["question"] == "Q1")
    s1 = next(r for r in s["by_question"] if r["question"] == "S1")
    assert q1["n"] == 2 and s1["n"] == 1 and s1["agreement"] == 0
    csv_text = call(tstore, A, "GET", "/api/queues/q1/export")
    assert "a@x:path" in str(csv_text) and "Q1=yes" in str(csv_text)


# ---------- rater manual ----------
from backend import manual


def test_manual_examples_pass_the_servers_checks():
    for ex in RATER["examples"]:
        res, problems = manual.check_rating(TREE_CFG, {"title": ex["title"], "abstract": ex["abstract"]}, ex["answers"])
        assert not problems, (ex["title"], problems)
        assert res["decision"].lower() in ex["result"].lower()


def test_manual_is_blind_to_the_study():
    text = manual.render(TREE_CFG, RATER).lower()
    for word in ("claude", "kappa", "third rater", "llm-driven", "prompt v1", "openalex", "known-item", "d3", "design aid"):
        assert word not in text, word


def test_quote_check():
    assert manual.quote_found("drop-in  GASOLINE", "Upgraded to drop\u2011in gasoline.")
    assert manual.quote_found("bio-oil ... jet fuel", "bio-oil that can be upgraded to jet fuel")
    assert not manual.quote_found("made-up words", "bio-oil")


# ---------- MCP endpoint ----------
from backend import mcp, oauth

RATER_ID = {"sub": "ai-u1", "label": "rater-1@example.org"}


def rpc(store, method, params=None, modern=True, rater=RATER_ID, headers=None):
    params = dict(params or {})
    h = {}
    if modern:
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
        h = {"mcp-protocol-version": "2026-07-28", "mcp-method": method}
        if method in ("tools/call", "prompts/get"):
            h["mcp-name"] = params.get("name")
        if method == "resources/read":
            h["mcp-name"] = params.get("uri")
    h.update(headers or {})
    status, _, body = mcp.handle_http(store, rater, "POST", h,
                                      _json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
    return status, _json.loads(body)


@pytest.fixture
def mstore(tmp_path):
    s = LocalStore(tmp_path)
    s.put_json("queues/q1/queue.json", TREE_CFG)
    recs = [{"id": f"r{i}", "title": f"A review of machine learning for biodiesel {i}",
             "abstract": "We review neural networks that predict biodiesel yield from waste cooking oil by transesterification."}
            for i in range(3)]
    s.put_json("queues/q1/records.json", recs)
    s.put_json("queues/q1/rater.json", RATER)
    return s


def tool(store, name, args=None, rater=RATER_ID):
    st, out = rpc(store, "tools/call", {"name": name, "arguments": args or {}}, rater=rater)
    assert st == 200, out
    return out["result"]


def test_mcp_legacy_initialize_and_modern_discover(mstore):
    st, out = rpc(mstore, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}, modern=False)
    assert st == 200 and out["result"]["protocolVersion"] == "2025-06-18"
    st, out = rpc(mstore, "server/discover")
    assert "2026-07-28" in out["result"]["supportedVersions"]
    assert out["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "literature-screening"


def test_mcp_header_and_version_checks(mstore):
    st, out = rpc(mstore, "tools/list", headers={"mcp-method": "tools/call"})
    assert st == 400 and out["error"]["code"] == -32020
    status, _, body = mcp.handle_http(mstore, RATER_ID, "POST", {"mcp-protocol-version": "1900-01-01", "mcp-method": "tools/list"},
                                      _json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                                   "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}}}))
    assert status == 400 and _json.loads(body)["error"]["code"] == -32022
    st, out = rpc(mstore, "nope/nothing")
    assert st == 404 and out["error"]["code"] == -32601
    assert mcp.handle_http(mstore, RATER_ID, "GET", {}, "")[0] == 405
    assert mcp.handle_http(mstore, RATER_ID, "POST", {"origin": "https://evil.example"}, "{}")[0] == 403


def test_mcp_rating_flow(mstore):
    ver = tool(mstore, "get_guidelines")["structuredContent"]["manual_version"]
    rec = tool(mstore, "get_next_record")["structuredContent"]
    assert "design_aid" not in str(rec) and "draft" not in str(rec) and "id" not in rec
    answers = {"Q1": {"answer": "yes", "quote": "We review"},
               "Q2": {"answer": "yes", "quote": "neural networks"},
               "Q3": {"answer": "yes", "quote": "waste cooking oil", "codes": ["FS2"]},
               "Q4": {"answer": "yes", "quote": "biodiesel yield", "codes": ["F3", "R-FAME"]},
               "Q7": {"answer": "no"}, "S1": {"answer": "no"}, "S2": {"answer": "no"}, "S3": {"answer": "no"},
               "S4": {"answer": "no"}, "S5": {"answer": "yes"}}
    base = {"assignment_id": rec["assignment_id"], "manual_version": ver, "model": "test-model 1"}
    bad = tool(mstore, "submit_rating", {**base, "answers": {**answers, "Q2": {"answer": "yes", "quote": "random forests"}}})
    assert bad["isError"] and "Q2" in bad["content"][0]["text"]
    bad = tool(mstore, "submit_rating", {**base, "answers": {**answers, "Q3": {"answer": "yes", "quote": "waste cooking oil"}}})
    assert bad["isError"] and "codes" in bad["content"][0]["text"]
    bad = tool(mstore, "submit_rating", {**base, "manual_version": "v2-old", "answers": answers})
    assert bad["isError"] and "manual has changed" in bad["content"][0]["text"]
    ok = tool(mstore, "submit_rating", {**base, "answers": answers, "other_stages": ["PROP", "CHEM"]})
    assert not ok.get("isError") and ok["structuredContent"]["primary_stage"] == "CHEM"
    again = tool(mstore, "submit_rating", {**base, "answers": answers})
    assert again["isError"]
    # another rater cannot use this assignment
    other = tool(mstore, "submit_rating", {**base, "answers": answers}, rater={"sub": "ai-u2", "label": "x"})
    assert other["isError"] and "another rater" in other["content"][0]["text"]
    stored = mstore.get_json(f"queues/q1/decisions/ai-u1/{mcp.read_assignment(mcp.secret(mstore), rec['assignment_id'], 'ai-u1')[1]}.json")
    assert stored["decision"] == "include" and stored["fields"]["stage"] == ["PROP"] and stored["model"] == "test-model 1"
    assert stored["ai"] and stored["manual_version"] == ver
    assert tool(mstore, "get_progress")["structuredContent"]["rated"] == 1


def test_mcp_raters_get_different_orders(mstore):
    a = mcp.rater_order([f"r{i}" for i in range(20)], "ai-u1")
    b = mcp.rater_order([f"r{i}" for i in range(20)], "ai-u2")
    assert a != b and sorted(a) == sorted(b)


# ---------- OAuth front ----------
BASE = "https://api.example.org"


@pytest.fixture
def oenv(monkeypatch):
    monkeypatch.setenv("MCP_CLIENT_ID", "cog-client")
    monkeypatch.setenv("COGNITO_DOMAIN", "https://login.example.org")
    monkeypatch.setenv("USER_POOL_ID", "us-east-1_TEST")
    monkeypatch.setenv("AWS_REGION", "us-east-1")


def test_oauth_discovery_and_registration(oenv):
    st, _, body = oauth.handle_http(b"k" * 32, BASE, "GET", "/.well-known/oauth-protected-resource/mcp", {}, {}, "")
    prm = _json.loads(body)
    assert prm["resource"] == BASE + "/mcp" and prm["authorization_servers"] == [BASE]
    meta = _json.loads(oauth.handle_http(b"k" * 32, BASE, "GET", "/.well-known/oauth-authorization-server", {}, {}, "")[2])
    assert meta["issuer"] == BASE and "S256" in meta["code_challenge_methods_supported"]
    assert meta["authorization_response_iss_parameter_supported"] is True
    st, _, body = oauth.handle_http(b"k" * 32, BASE, "POST", "/oauth/register", {}, {},
                                    _json.dumps({"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]}))
    assert st == 201 and _json.loads(body)["client_id"]
    st, _, _ = oauth.handle_http(b"k" * 32, BASE, "POST", "/oauth/register", {}, {},
                                 _json.dumps({"redirect_uris": ["https://evil.example/cb"]}))
    assert st == 400


def test_oauth_authorize_callback_token(oenv):
    from urllib.parse import parse_qs, urlparse
    key = b"k" * 32
    q = {"response_type": "code", "client_id": "screening-connector", "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect",
         "state": "xyz", "code_challenge": "abc", "code_challenge_method": "S256", "resource": BASE + "/mcp"}
    st, h, _ = oauth.handle_http(key, BASE, "GET", "/oauth/authorize", q, {}, "")
    loc = urlparse(h["location"]); lq = parse_qs(loc.query)
    assert st == 302 and loc.netloc == "login.example.org" and lq["redirect_uri"] == [BASE + "/oauth/callback"]
    assert lq["client_id"] == ["cog-client"] and lq["code_challenge"] == ["abc"] and "resource" not in lq
    st, h, _ = oauth.handle_http(key, BASE, "GET", "/oauth/callback", {"code": "C1", "state": lq["state"][0]}, {}, "")
    back = urlparse(h["location"]); bq = parse_qs(back.query)
    assert back.netloc == "chatgpt.com" and bq == {"code": ["C1"], "state": ["xyz"], "iss": [BASE]}
    sent = {}

    def fake_post(url, form):
        sent.update(form)
        return 200, {"access_token": "AT", "refresh_token": "RT", "id_token": "IT", "expires_in": 3600, "token_type": "Bearer"}
    out = oauth.token(BASE, {"grant_type": "authorization_code", "code": "C1", "code_verifier": "V",
                             "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect"}, post=fake_post)
    assert sent["redirect_uri"] == BASE + "/oauth/callback" and sent["code_verifier"] == "V" and sent["client_id"] == "cog-client"
    assert out["access_token"] == "AT" and "id_token" not in out
    with pytest.raises(oauth.AuthError):
        oauth.callback(key, BASE, {"code": "C1", "state": lq["state"][0][:-2] + "xx"})


def _make_token(claims, kid="k1"):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nums = key.public_key().public_numbers()
    jwk = {"kid": kid, "n": oauth._b64(nums.n.to_bytes(256, "big")), "e": oauth._b64(nums.e.to_bytes(3, "big"))}
    h = oauth._b64(_json.dumps({"alg": "RS256", "kid": kid}).encode())
    p = oauth._b64(_json.dumps(claims).encode())
    sig = key.sign(f"{h}.{p}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{h}.{p}.{oauth._b64(sig)}", {"keys": [jwk]}


def test_access_token_verification(oenv):
    import time as _t
    oauth._JWKS.clear()
    good = {"iss": oauth.issuer(), "token_use": "access", "client_id": "cog-client", "exp": _t.time() + 600,
            "sub": "u1", "cognito:groups": ["ai-raters"], "username": "u1"}
    tok, jwks = _make_token(good)
    assert oauth.verify(tok, fetch=lambda url: jwks)["sub"] == "u1"
    tampered = tok.rsplit(".", 1)[0][:-4] + "AAAA." + tok.rsplit(".", 1)[1]
    with pytest.raises(oauth.AuthError):
        oauth.verify(tampered, fetch=lambda url: jwks)
    oauth._JWKS.clear()
    tok2, jwks2 = _make_token({**good, "cognito:groups": ["researchers"]}, kid="k2")
    with pytest.raises(oauth.AuthError) as e:
        oauth.verify(tok2, fetch=lambda url: jwks2)
    assert e.value.status == 403
    oauth._JWKS.clear()
    tok3, jwks3 = _make_token({**good, "client_id": "web-client"}, kid="k3")
    with pytest.raises(oauth.AuthError) as e:
        oauth.verify(tok3, fetch=lambda url: jwks3)
    assert e.value.status == 401


def test_lambda_routes_mcp_without_token_to_401(oenv, mstore, monkeypatch):
    monkeypatch.setattr(app, "_store", mstore)
    ev = {"rawPath": "/mcp", "requestContext": {"http": {"method": "POST"}, "domainName": "api.example.org"},
          "headers": {}, "body": "{}"}
    r = app.handler(ev, None)
    assert r["statusCode"] == 401 and "resource_metadata" in r["headers"]["www-authenticate"]
