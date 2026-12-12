"""Small OpenAlex client for the pipeline scripts (standard library only).

Records come back in the queue's record shape: id, title, abstract, doi, url, year, venue, type, meta.openalex_id.
Set OPENALEX_MAILTO to your e-mail address to use OpenAlex's polite pool.
"""
import json
import os
import time
import urllib.parse
import urllib.request

API = "https://api.openalex.org"
SELECT = "id,doi,title,abstract_inverted_index,publication_year,primary_location,type,referenced_works"


def _get(path, params):
    params = dict(params)
    if os.environ.get("OPENALEX_MAILTO"):
        params["mailto"] = os.environ["OPENALEX_MAILTO"]
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return json.load(r)
        except Exception:  # noqa: BLE001 - retry network errors and 429s alike
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def abstract(inv):
    if not inv:
        return ""
    pos = sorted((p, w) for w, ps in inv.items() for p in ps)
    return " ".join(w for _, w in pos)


def short(wid):
    return (wid or "").rsplit("/", 1)[-1]


def to_record(w, rid):
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    doi = (w.get("doi") or "").replace("https://doi.org/", "")
    return {"id": rid, "title": w.get("title") or "", "abstract": abstract(w.get("abstract_inverted_index")),
            "doi": doi, "url": loc.get("landing_page_url") or "", "year": str(w.get("publication_year") or ""),
            "venue": src.get("display_name") or "", "type": w.get("type") or "",
            "meta": {"openalex_id": short(w.get("id")), "abstract_source": "OpenAlex" if w.get("abstract_inverted_index") else ""}}


def works(ids, select=SELECT):
    """Fetch works by OpenAlex ID ('W123'), 50 per request. Returns {short id: work}."""
    ids = [short(i) for i in ids if i]
    out = {}
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        res = _get("/works", {"filter": "openalex_id:" + "|".join(batch), "per-page": 50, "select": select})
        for w in res.get("results", []):
            out[short(w["id"])] = w
    return out


def work_by_doi(doi, select=SELECT):
    res = _get("/works", {"filter": f"doi:{doi}", "per-page": 1, "select": select})
    r = res.get("results") or []
    return r[0] if r else None
