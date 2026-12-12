"""arXiv: search and look up preprints, and find an open PDF for a work by its title or DOI.

Follows arXiv's API terms of use and user manual:
  - no more than one request every three seconds, one connection at a time, for every machine we run on
    together (this pacer covers one process; run one arXiv job at a time);
  - at most 2,000 results per call and 30,000 per query; queries are paged with start / max_results;
  - metadata is CC0; PDFs are fetched for reading only, never re-served (the deposit leaves them out).
Projects using the API are asked to acknowledge: "Thank you to arXiv for use of its open access interoperability."
"""
import re
import urllib.parse
import xml.etree.ElementTree as ET

from . import http

API = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom",
      "os": "http://a9.com/-/spec/opensearch/1.1/"}
PAGE_MAX, QUERY_MAX = 2000, 30000
PACER = http.Pacer(3.0, serial=True)


class ArxivError(Exception):
    pass


def _text(el, path):
    x = el.find(path, NS)
    return re.sub(r"\s+", " ", x.text).strip() if x is not None and x.text else ""


def parse(feed_bytes):
    """Atom feed → (total, [entry dicts]). An error comes back as a feed with one entry whose id is an error URL."""
    root = ET.fromstring(feed_bytes)
    total = int(_text(root, "os:totalResults") or 0)
    out = []
    for e in root.findall("a:entry", NS):
        eid = _text(e, "a:id")
        if "/api/errors" in eid:
            raise ArxivError(_text(e, "a:summary") or "arXiv returned an error")
        pdf = next((l.get("href") for l in e.findall("a:link", NS) if l.get("title") == "pdf"), "")
        aid = eid.rsplit("/abs/", 1)[-1]
        out.append({"id": aid, "id_base": re.sub(r"v\d+$", "", aid), "title": _text(e, "a:title"), "abstract": _text(e, "a:summary"),
                    "published": _text(e, "a:published"), "updated": _text(e, "a:updated"),
                    "authors": [_text(a, "a:name") for a in e.findall("a:author", NS)],
                    "doi": _text(e, "arxiv:doi").lower(), "journal_ref": _text(e, "arxiv:journal_ref"),
                    "category": (e.find("arxiv:primary_category", NS).get("term") if e.find("arxiv:primary_category", NS) is not None else ""),
                    "pdf": pdf or (f"https://arxiv.org/pdf/{aid}" if aid else "")})
    return total, out


def query(search_query=None, id_list=None, start=0, max_results=100, sort_by=None, sort_order=None):
    if max_results > PAGE_MAX:
        raise ValueError(f"arXiv returns at most {PAGE_MAX} results per call")
    if start + max_results > QUERY_MAX:
        raise ValueError(f"arXiv returns at most {QUERY_MAX} results per query; narrow it")
    params = {"start": start, "max_results": max_results}
    if search_query:
        params["search_query"] = search_query
    if id_list:
        params["id_list"] = ",".join(id_list)
    if sort_by:
        params["sortBy"], params["sortOrder"] = sort_by, sort_order or "descending"
    raw = http.fetch(f"{API}?{urllib.parse.urlencode(params)}", raw=True, pacer=PACER, retries=4, max_wait=60)
    return parse(raw)


def search(search_query, limit=None, page=500):
    """Every entry matching the query, page by page (each page waits its 3 s turn)."""
    start, n = 0, 0
    while True:
        total, entries = query(search_query, start=start, max_results=page)
        for e in entries:
            yield e
            n += 1
            if limit and n >= limit:
                return
        start += len(entries)
        if not entries or start >= min(total, QUERY_MAX):
            return


def by_ids(ids):
    out = {}
    ids = list(ids)
    for i in range(0, len(ids), 200):
        _, entries = query(id_list=ids[i:i + 200], max_results=200)
        for e in entries:
            out[e["id_base"]] = e
    return out


def _norm(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def find(title, doi=""):
    """The arXiv record of a published work, matched on DOI or on its exact (normalised) title, or None."""
    words = [w for w in _norm(title).split() if len(w) > 3][:8]
    if len(words) < 2:
        return None
    _, entries = query(" AND ".join(f"ti:{w}" for w in words), max_results=10)
    for e in entries:
        if (doi and e["doi"] == doi.lower()) or _norm(e["title"]) == _norm(title):
            return e
    return None
