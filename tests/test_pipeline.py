"""Runs the whole pipeline on a local store: simulated OpenAlex, Crossref, Semantic Scholar and PDF hosts, and the
simulated model connection, with the human steps written straight into the queues. Checks every stage hands its
output to the next and that the homepage plan follows."""
import json
import os
import random
import shutil
import urllib.parse

import pytest

from backend import study
from backend.store import LocalStore
from pipeline import __main__ as cli
from pipeline.connectors import http
from scripts import build_reference_queues as brq

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RANGES = {"S1Q": range(1000, 1200), "S2Q": range(1100, 1300), "S6Q": range(1000, 1600), "machine learning AND fuel": range(1050, 1250)}
REVIEWS = [f"W{9000 + i}" for i in range(1, 9)]


def work(w):
    n = int(w[1:])
    refs = [f"W{1000 + (n * 7 + k * 13) % 600}" for k in range(12)] if w in REVIEWS else []
    return {"id": f"https://openalex.org/{w}", "doi": f"https://doi.org/10.1000/{w.lower()}",
            "title": f"Machine learning for biodiesel property {n}" if n % 2 else f"Neural network for engine emissions {n}",
            "abstract_inverted_index": None if n % 5 == 0 else {"We": [0], "model": [1], "fuel": [2], str(n): [3]},
            "publication_year": 2020 + n % 6, "primary_location": {"source": {"display_name": "Fuel"}, "landing_page_url": ""},
            "type": "article", "referenced_works": [f"https://openalex.org/{r}" for r in refs]}


def fake_fetch(url, method="GET", headers=None, body=None, timeout=120, retries=5, raw=False, **kw):
    u = urllib.parse.urlparse(url)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    if u.netloc == "pdf.example":
        return b"%PDF-1.4 simulated"
    if u.netloc == "api.openalex.org":
        if u.path.startswith("/works/W"):
            w = u.path.rsplit("/", 1)[-1]
            return {"best_oa_location": {"pdf_url": f"https://pdf.example/{w}.pdf"} if int(w[1:]) % 4 else None, "locations": []}
        f = q.get("filter", "") + q.get("search", "")
        if "openalex_id:" in f:
            ids = f.split("openalex_id:")[1].split(",")[0].split("|")
            return {"results": [work(w) for w in ids], "meta": {"count": len(ids)}}
        if f.startswith("doi:"):
            return {"results": [], "meta": {"count": 0}}
        if f.startswith("cites:"):
            n = int(f.split("cites:W")[1])
            res = [work(f"W{1500 + (n + k) % 100}") for k in range(5)]
        else:
            rng = next((r for k, r in RANGES.items() if k in f), range(1000, 1030))
            res = [work(f"W{i}") for i in rng]
        if q.get("per-page") == "1":
            return {"results": res[:1], "meta": {"count": len(res)}}
        return {"results": res, "meta": {"count": len(res), "next_cursor": None}}
    if u.netloc == "api.crossref.org":
        doi = urllib.parse.unquote(u.path.split("/works/")[1])
        n = int(doi.rsplit("w", 1)[-1]) if doi.startswith("10.1000/w") else 1
        if doi == "10.1136/bmj.n71" or n % 3 == 0:
            return {"message": {"abstract": "<jats:p>Recovered abstract about fuel models</jats:p>"}}
        raise http.HttpError(404, "not found", url)
    if u.netloc == "doi.org":
        if "10.1000/" in u.path:
            return {"responseCode": 1}
        raise http.HttpError(404, "not found", url)
    if u.netloc == "www.ebi.ac.uk":
        if "/search" in u.path:
            d = urllib.parse.unquote(q.get("query", "")).split('"')[1]
            n = int(d.rsplit("w", 1)[-1])
            ok = n % 12 == 0
            return {"resultList": {"result": [{"doi": d, "pmcid": f"PMC{n}", "isOpenAccess": "Y"}] if ok else []}}
        return b"<article><body><p>" + b"Europe PMC full text. " * 200 + b"</p></body></article>"
    if u.netloc == "export.arxiv.org":
        # works without an open copy elsewhere (number divisible by 4) have an arXiv preprint when divisible by 8
        import re as _re
        m = _re.search(r"ti:(\d{4})", urllib.parse.unquote_plus(u.query))
        hit = f"W{m.group(1)}" if m and int(m.group(1)) % 8 == 0 else None
        entry = (f'<entry><id>http://arxiv.org/abs/2401.0{hit[1:]}v1</id><title>{work(hit)["title"]}</title><summary>s</summary>'
                 f'<link href="https://pdf.example/arxiv-{hit}.pdf" title="pdf" rel="related"/></entry>') if hit else ""
        return (f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
                f'<opensearch:totalResults>{1 if hit else 0}</opensearch:totalResults>{entry}</feed>').encode()
    if u.netloc == "api.semanticscholar.org":
        return [{"abstract": "Abstract from Semantic Scholar", "openAccessPdf": None} for _ in body["ids"]]
    raise AssertionError(f"unexpected request {url}")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(http, "fetch", fake_fetch)
    monkeypatch.setattr(brq, "TEST_N", 120)
    monkeypatch.setattr(brq, "DEV_N", 40)
    monkeypatch.setattr(brq, "EXTRACT_N", 10)
    monkeypatch.setattr("pipeline.fulltext.pdf_text", lambda data: "Simulated full text of a study.")
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    store = LocalStore(str(data))
    prompts = tmp_path / "prompts"
    shutil.copytree(os.path.join(ROOT, "prompts"), prompts)
    for s, text in (("s1", "filter=title_and_abstract.search:(S1Q)"), ("s2", "# strategy 1 plus topics\nfilter=title_and_abstract.search:(S1Q)\nfilter=topics.id:S2Q"),
                    ("s3", "machine learning for sustainable fuels"), ("s6", "filter=topics.id:S6Q")):
        (prompts / "queries" / f"{s}.txt").write_text(text)
    return store, str(data), str(prompts)


def run(*argv):
    return cli.main(list(argv))


def finalize(store, q, rng, stage_of=None):
    for r in store.get_json(f"queues/{q}/records.json", []):
        inc = rng.random() < 0.4
        dec = "include" if inc else "exclude"
        store.put_json(f"queues/{q}/final/{r['id']}.json", {"decision": dec, "fields": {"primary": rng.choice(["PROP", "USE", "CHEM"]) if inc else None}, "note": "", "by": "a@x"})
        for sub in ("h1", "h2"):
            store.put_json(f"queues/{q}/decisions/{sub}/{r['id']}.json", {"decision": dec, "reviewer": f"{sub}@x"})


def test_whole_pipeline(env):
    store, data, prompts = env
    rng = random.Random(7)
    # --- human steps: the domain-review queue, reconciled
    cfg = json.load(open(os.path.join(ROOT, "queues", "domain-reviews", "queue.json")))
    store.put_json("queues/domain-reviews/queue.json", cfg)
    store.put_json("queues/domain-reviews/records.json",
                   [{"id": f"dr-{i:03d}", "title": f"Review {w}", "abstract": "", "doi": "", "meta": {"openalex_id": w}} for i, w in enumerate(REVIEWS, 1)])
    for i, w in enumerate(REVIEWS, 1):
        store.put_json(f"queues/domain-reviews/final/dr-{i:03d}.json", {"decision": "include", "fields": {"primary": ["PROP", "USE"][i % 2]}, "note": ""})
    for q in ("known-items", "test-sample", "dev-sample", "extraction-reference"):
        store.put_json(f"queues/{q}/queue.json", json.load(open(os.path.join(ROOT, "queues", q, "queue.json"))))
    study.put_split(store, {"sub": "a", "email": "a@x", "researcher": True}, {"seed": 1})
    store.put_json("study/settings.json", {"cost_cap_usd": 50})
    user = {"sub": "a", "email": "a@x", "researcher": True}
    for mid, kind, batch in (("m-prop", "proprietary", True), ("m-open", "open", False), ("embedding", "embedding", False)):
        study.put_item(store, user, "models", mid, {"name": mid, "version_id": f"sim-{mid}", "kind": kind, "api": "fake",
                                                    "batch": batch, "price_in": 1, "price_out": 5, "price_cache": 0.1})

    run("check", "--local", data)
    assert study.get_connectors(store)["results"]["OpenAlex"]["ok"]
    run("known-items", "--local", data)
    finalize(store, "known-items", rng)
    run("prompt", "push", "--local", data, "--dir", prompts)
    kinds = {p.get("kind") for p in study.items(store, "prompt_versions")}
    assert {"screening", "fulltext", "synthesis", "query_writer", "query_s1", "query_s2", "query_s3", "query_s6"} <= kinds
    run("prompt", "push", "--local", data, "--dir", prompts)  # unchanged texts add no versions
    assert len(study.items(store, "prompt_versions")) == len(kinds)

    for s in ("s1", "s2", "s4", "s6"):
        run("search", "--local", data, "--strategy", s)
    assert study.get_settings(store, user)["pool_size"] == 600
    for m in ("m-prop", "m-open"):
        run("search", "--local", data, "--strategy", "s5", "--model", m)
    run("search", "--local", data, "--strategy", "s3")
    runs = {(r["strategy"], r.get("model")): r for r in study.items(store, "search_runs")}
    assert runs[("s1", None)]["n_ids"] == 200 and runs[("s2", None)]["n_ids"] == 300  # strategy 2 is the union of its two lines
    assert runs[("s3", None)]["n_ids"] == 250  # the mean size of strategies 1 and 2

    run("enrich", "--local", data)
    en = store.get_json("study/pipeline/enrich.json")
    assert en["filled"] == en["missing_before"] > 0

    run("samples", "--local", data)
    assert len(store.get_json("queues/test-sample/records.json")) == 120
    finalize(store, "test-sample", rng)
    finalize(store, "dev-sample", rng)

    with pytest.raises(SystemExit):  # prompts cannot be frozen before the labels are locked
        run("freeze", "--local", data, "--out", "hashes")
    run("lock", "--local", data, "--out", "hashes")
    assert study.is_locked(store, "test-sample") and os.path.exists("hashes/HASHES.md")
    for m in ("m-prop", "m-open"):
        run("screen", "--local", data, "--model", m, "--sample", "dev-sample")
    sv = [p for p in study.items(store, "prompt_versions") if p["kind"] == "screening"][-1]
    assert sv["dev_sensitivity"] is not None
    with pytest.raises(SystemExit):  # the model runs need a frozen prompt
        run("screen", "--local", data, "--model", "m-prop", "--repeat", "1")
    with pytest.raises(study.StudyError):  # the final version must be one that exists
        study.put_settings(store, user, {"prompt_final": "v99"})
    study.put_settings(store, user, {"prompt_final": sv["version"]})
    run("freeze", "--local", data, "--out", "hashes")
    assert all(p.get("frozen") for p in study.items(store, "prompt_versions"))
    assert "Prompt screening" in open("hashes/HASHES.md").read()

    run("extraction-sample", "--local", data)
    assert len(store.get_json("queues/extraction-reference/records.json")) == 10
    for r in store.get_json("queues/extraction-reference/records.json"):
        store.put_json(f"queues/extraction-reference/final/{r['id']}.json", {"decision": "extracted", "fields": {"fuel": "x"}, "note": ""})
        for sub in ("h1", "h2"):
            store.put_json(f"queues/extraction-reference/decisions/{sub}/{r['id']}.json", {"decision": "extracted", "reviewer": f"{sub}@x"})
    run("lock", "--local", data, "--name", "extraction", "--queues", "extraction-reference", "--out", "hashes")

    for m in ("m-prop", "m-open"):
        for rep in ("1", "2", "3"):
            run("screen", "--local", data, "--model", m, "--repeat", rep)
    mr = [r for r in study.items(store, "model_runs") if r["model"] in ("m-prop", "m-open")]
    assert len(mr) == 36 and all(r["status"] == "done" for r in mr)
    run("baselines", "--local", data)
    run("fulltext", "--local", data)
    ft = store.get_json("study/pipeline/fulltext.json")
    assert 0 < ft["got"] < ft["wanted"] and ft["routes"]["none"] > 0
    assert ft["routes"].get("arxiv", 0) > 0 and ft["routes"].get("europepmc", 0) > 0
    assert os.path.exists("fulltext_missing.csv")
    manual = tmp_dir = os.path.abspath("manual")
    os.makedirs(manual)
    first_missing = open("fulltext_missing.csv").read().splitlines()[1].split(",")[0]
    open(os.path.join(manual, f"{first_missing}.pdf"), "wb").write(b"%PDF-1.4 by hand")
    run("fulltext", "--local", data, "--import", manual)
    assert store.get_json("study/pipeline/fulltext.json")["log"][first_missing]["route"] == "manual"
    for m in ("m-prop", "m-open"):
        for rep in ("1", "2", "3"):
            run("extract", "--local", data, "--model", m, "--repeat", rep)
    assert all(r.get("stage") == "full-text" for r in study.items(store, "model_runs") if r["model"] in ("m-prop", "m-open"))
    run("synthesise-all", "--local", data)
    run("verify", "--local", data, "--claims", "20")
    ver = store.get_json("study/pipeline/verify.json")
    assert ver["claims_added"] == 20 and ver["cited_not_given"]
    run("search", "--local", data, "--strategy", "s1", "--rerun")
    run("export", "--local", data, "--out", "exports", "--resamples", "50")
    assert os.path.exists("exports/validity.csv")
    run("deposit", "--local", data, "--out", "deposit")
    z = os.listdir("deposit")[0]
    import zipfile
    names = zipfile.ZipFile(os.path.join("deposit", z)).namelist()
    assert "MANIFEST.sha256" in names and not any("@" in n for n in names)
    blob = zipfile.ZipFile(os.path.join("deposit", z)).read("study/settings.json").decode()
    assert "@" not in blob

    p = study.plan(store, user)
    st = {x["id"]: x["status"] for x in p["steps"]}
    for done in ("access", "split", "lock", "extract-ref", "cited", "known", "queries", "search", "llm-query", "semantic", "enrich", "samples",
                 "dev", "test", "prompt", "screen", "baselines", "ft-extract", "synthesis", "verify", "outcomes"):
        assert st[done] == "done", (done, st[done])
    assert st["lock"] == "done" and st["freeze"] == "in progress"  # the freeze waits for the public commit link
    assert p["spent_usd"] > 0 and p["steps"][0]["last_job"]["command"] == "check"
    jobs = study.list_jobs(store)
    failed = sorted(j["command"] for j in jobs if j["status"] != "done")
    assert failed == ["freeze"], failed  # the refusal the test provokes on purpose (the early screen stops before its job starts)


def test_cost_cap_stops_a_paid_run(env):
    store, data, prompts = env
    user = {"sub": "a", "email": "a@x", "researcher": True}
    study.put_item(store, user, "models", "pricey", {"name": "pricey", "version_id": "x", "kind": "proprietary", "api": "anthropic",
                                                     "price_in": 1000, "price_out": 1000})
    store.put_json("queues/dev-sample/records.json", [{"id": "ds-1", "title": "t", "abstract": "a"}])
    run("prompt", "push", "--local", data, "--dir", prompts)
    store.put_json("study/settings.json", {"cost_cap_usd": 1})
    with pytest.raises(SystemExit) as e:
        run("screen", "--local", data, "--model", "pricey", "--sample", "dev-sample")
    assert "cost cap" in str(e.value)
    store.put_json("study/settings.json", {})
    with pytest.raises(SystemExit) as e:
        run("screen", "--local", data, "--model", "pricey", "--sample", "dev-sample")
    assert "set the cost cap" in str(e.value)


def test_decide_follows_the_tree():
    from pipeline.screen import decide, primary_tree
    t = json.load(open(os.path.join(ROOT, "queues", "test-sample", "queue.json")))["tree"]
    yes = {f"Q{i}": "yes" for i in range(1, 7)} | {"Q7": "no", "S1": "no", "S2": "no", "S3": "yes"}
    assert decide(t, json.dumps({"answers": yes}))["d"] == "include"
    assert decide(t, "Sure! " + json.dumps({"answers": {**yes, "Q2": "no"}}))["d"] == "exclude"
    assert decide(t, json.dumps({"answers": {**yes, "Q3": {"answer": "unclear"}}}))["d"] == "unsure"
    assert decide(t, "no json here")["d"] == "unsure"


def test_secrets_never_from_files(monkeypatch):
    from pipeline.connectors import secrets
    monkeypatch.setenv("MY_KEY", "abc")
    assert secrets.get("MY_KEY") == "abc"
    with pytest.raises(secrets.MissingSecret):
        secrets.get("NOT_SET_ANYWHERE")
