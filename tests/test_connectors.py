"""Connector behaviour that needs no network: pacing, retries after 429, and arXiv's Atom feed."""
import io
import threading
import time
import urllib.error

from pipeline.connectors import http


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_pacer_spaces_requests_across_threads():
    p = http.Pacer(0.15)
    stamps = []

    def go():
        with p:
            stamps.append(time.monotonic())
    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    stamps.sort()
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert all(g >= 0.13 for g in gaps), gaps


def test_429_waits_for_retry_after_then_succeeds(monkeypatch):
    calls = []

    def urlopen(req, timeout=0):
        calls.append(time.monotonic())
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"retry-after": "0.3"}, io.BytesIO(b"slow down"))
        return FakeResp(b'{"ok": true}')
    monkeypatch.setattr(http.urllib.request, "urlopen", urlopen)
    p = http.Pacer(0.05)
    assert http.fetch("https://example.org/x", pacer=p, retries=5) == {"ok": True}
    assert len(calls) == 3 and calls[1] - calls[0] >= 0.28 and calls[2] - calls[1] >= 0.28


def test_429_gives_up_after_the_last_retry(monkeypatch):
    def urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"retry-after": "0.01"}, io.BytesIO(b"no"))
    monkeypatch.setattr(http.urllib.request, "urlopen", urlopen)
    try:
        http.fetch("https://example.org/x", pacer=http.Pacer(0.01), retries=2)
    except http.HttpError as e:
        assert e.status == 429
    else:
        raise AssertionError("expected HttpError")


def test_semantic_scholar_paces_by_key(monkeypatch):
    from pipeline.connectors import semanticscholar as s2, secrets
    monkeypatch.setattr(s2, "_pacer", None)
    monkeypatch.setattr(secrets, "get", lambda name, required=True: None)
    assert s2.pacer().interval == 3.5
    monkeypatch.setattr(s2, "_pacer", None)
    monkeypatch.setattr(secrets, "get", lambda name, required=True: "k" if name == "S2_API_KEY" else None)
    assert s2.pacer().interval == 1.1


def test_arxiv_feed_and_limits():
    import os
    import pytest
    from pipeline.connectors import arxiv
    raw = open(os.path.join(os.path.dirname(__file__), "data", "arxiv_sample.xml"), "rb").read()
    total, entries = arxiv.parse(raw)
    assert total == 1 and entries[0]["id"].startswith("2412.17006") and entries[0]["pdf"].startswith("https://arxiv.org/pdf/")
    assert entries[0]["title"] and entries[0]["authors"]
    with pytest.raises(ValueError):
        arxiv.query("abs:x", max_results=2001)
    with pytest.raises(ValueError):
        arxiv.query("abs:x", start=29900, max_results=200)
    err = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/api/errors#incorrect_id_format</id>'
           b'<summary>incorrect id format</summary></entry></feed>')
    with pytest.raises(arxiv.ArxivError):
        arxiv.parse(err)
    assert arxiv.PACER.interval == 3.0 and arxiv.PACER.serial


def test_semantic_scholar_batch_of_unknown_dois_is_empty(monkeypatch):
    from pipeline.connectors import semanticscholar as s2
    def boom(*a, **k):
        raise http.HttpError(400, '{"error":"No valid paper ids given"}', "x")
    monkeypatch.setattr(http, "fetch", boom)
    assert s2.papers_by_doi(["10.1/none"]) == {"10.1/none": None}
