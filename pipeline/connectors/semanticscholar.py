"""Semantic Scholar: abstracts and open-access PDF links by DOI, 500 per request, paced to the rate limit.

Semantic Scholar gives an API key a dedicated rate of one request per second on all endpoints; without a key,
requests share one pool with every other anonymous user and are throttled at busy times. So:
  with a key      one request every 1.1 s (S2_INTERVAL to change), from all threads of this process together
  without a key   one request every 3.5 s, and long back-offs on a 429 (the shared pool is often exhausted)
A 429 pushes every later request back by the server's Retry-After, or by an exponential backoff with jitter.
The key comes from the environment variable S2_API_KEY or the Secrets Manager secret named in S2_KEY_NAME
(default prisma-review/semantic-scholar).
"""
import os

from . import http, secrets

API = "https://api.semanticscholar.org/graph/v1"
BATCH = 500  # the batch endpoint's limit on IDs per request
_pacer = None


def _key():
    return secrets.get("S2_API_KEY", required=False) or secrets.get(os.environ.get("S2_KEY_NAME", "prisma-review/semantic-scholar"), required=False)


def pacer():
    global _pacer
    if _pacer is None:
        default = 1.1 if _key() else 3.5
        _pacer = http.Pacer(float(os.environ.get("S2_INTERVAL", default)))
    return _pacer


def _headers():
    k = _key()
    return {"x-api-key": k} if k else {}


def _fetch(url, **kw):
    keyed = bool(_key())
    return http.fetch(url, headers=_headers(), pacer=pacer(), retries=6 if keyed else 8, max_wait=60 if keyed else 300, **kw)


def papers_by_doi(dois, fields="abstract,openAccessPdf,externalIds"):
    """{doi (lower case): paper or None}"""
    out = {}
    dois = [d.lower() for d in dois if d]
    for i in range(0, len(dois), BATCH):
        batch = dois[i:i + BATCH]
        try:
            res = _fetch(f"{API}/paper/batch?fields={fields}", method="POST", body={"ids": [f"DOI:{d}" for d in batch]})
        except http.HttpError as e:
            if e.status == 400 and "No valid paper ids" in e.body:  # none of these DOIs is in Semantic Scholar
                res = [None] * len(batch)
            else:
                raise
        for d, p in zip(batch, res):
            out[d] = p
    return out


def paper(doi, fields="title,abstract,openAccessPdf,externalIds"):
    try:
        return _fetch(f"{API}/paper/DOI:{doi}?fields={fields}")
    except http.HttpError as e:
        if e.status == 404:
            return None
        raise
