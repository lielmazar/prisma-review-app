"""OpenAlex: works by ID or DOI, and searches paged with a cursor.

Records come back in the queue's record shape: id, title, abstract, doi, url, year, venue, type, meta.openalex_id.
Set OPENALEX_MAILTO to your e-mail address to use OpenAlex's polite pool; OPENALEX_API_KEY (environment or
Secrets Manager prisma-review/openalex) if you have a premium key.
"""
import os
import urllib.parse

from . import http, secrets

API = "https://api.openalex.org"
SELECT = "id,doi,title,abstract_inverted_index,publication_year,primary_location,type,referenced_works"
SEARCH_SELECT = "id,doi,title,abstract_inverted_index,publication_year,primary_location,type"


def _get(path, params):
    params = dict(params)
    if os.environ.get("OPENALEX_MAILTO"):
        params["mailto"] = os.environ["OPENALEX_MAILTO"]
    key = secrets.get(os.environ.get("OPENALEX_KEY_NAME", "OPENALEX_API_KEY"), required=False)
    if key:
        params["api_key"] = key
    return http.fetch(f"{API}{path}?{urllib.parse.urlencode(params)}")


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


def parse_queries(text):
    """A stored query is OpenAlex URL parameters (filter= and/or search=). Each line that starts with filter= or
    search= is one query; several such lines mean the union of their results. Lines starting with # are comments.
    A line may also hold several parameters joined with &."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    out = []
    for ln in lines:
        params = {}
        for part in ln.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                params[k.strip()] = v.strip()
        bad = set(params) - {"filter", "search"}
        if bad or not params:
            raise ValueError(f"each query line needs filter= and/or search= (found {sorted(params) or 'none'})")
        out.append(params)
    if not out:
        raise ValueError("no query line (filter= or search=) found")
    return out


def parse_query(text):
    """The first query of a stored text (see parse_queries)."""
    return parse_queries(text)[0]


def count(params):
    return _get("/works", {**params, "per-page": 1, "select": "id"}).get("meta", {}).get("count", 0)


def search(params, select=SEARCH_SELECT, per_page=200, limit=None):
    """Yield every work matching the parameters, paging with a cursor."""
    cursor, n = "*", 0
    while cursor:
        res = _get("/works", {**params, "per-page": per_page, "cursor": cursor, "select": select})
        for w in res.get("results", []):
            yield w
            n += 1
            if limit and n >= limit:
                return
        cursor = (res.get("meta") or {}).get("next_cursor")
        if not res.get("results"):
            return


def citing(wid, select=SEARCH_SELECT):
    """Works that cite a work (forward citation chaining)."""
    yield from search({"filter": f"cites:{short(wid)}"}, select=select)


def locations(wid):
    """Full-text routes OpenAlex lists for a work, in order: the best open-access PDF, other open-access PDFs,
    then landing pages (whose declared PDF link is tried next)."""
    w = _get(f"/works/{short(wid)}", {"select": "id,doi,best_oa_location,primary_location,locations"})
    out, seen = [], set()
    best = w.get("best_oa_location") or {}
    if best.get("pdf_url"):
        out.append(("openalex-best", best["pdf_url"]))
        seen.add(best["pdf_url"])
    for loc in w.get("locations") or []:
        if loc.get("pdf_url") and loc["pdf_url"] not in seen and loc.get("is_oa", True):
            out.append(("openalex-location", loc["pdf_url"]))
            seen.add(loc["pdf_url"])
    for loc in [best, w.get("primary_location") or {}] + list(w.get("locations") or []):
        lp = loc.get("landing_page_url")
        if lp and lp not in seen and loc.get("is_oa", True):
            out.append(("landing-page", lp))
            seen.add(lp)
    return out
