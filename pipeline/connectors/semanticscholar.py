"""Semantic Scholar: abstracts and open-access PDF links by DOI, 500 per request.

The API key, if you have one, comes from the environment variable S2_API_KEY or the Secrets Manager secret
named in S2_KEY_NAME (default prisma-review/semantic-scholar). Without a key the shared rate limit applies.
"""
import os

from . import http, secrets

API = "https://api.semanticscholar.org/graph/v1"


def _headers():
    key = secrets.get("S2_API_KEY", required=False) or secrets.get(os.environ.get("S2_KEY_NAME", "prisma-review/semantic-scholar"), required=False)
    return {"x-api-key": key} if key else {}


def papers_by_doi(dois, fields="abstract,openAccessPdf,externalIds"):
    """{doi (lower case): paper or None}"""
    out = {}
    dois = [d.lower() for d in dois if d]
    for i in range(0, len(dois), 500):
        batch = dois[i:i + 500]
        res = http.fetch(f"{API}/paper/batch?fields={fields}", method="POST", headers=_headers(),
                         body={"ids": [f"DOI:{d}" for d in batch]})
        for d, p in zip(batch, res):
            out[d] = p
    return out
