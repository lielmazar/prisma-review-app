"""Crossref: a work's metadata and abstract by DOI, and whether a DOI exists."""
import os
import re
import urllib.parse

from . import http

API = "https://api.crossref.org"


def _headers():
    m = os.environ.get("CROSSREF_MAILTO") or os.environ.get("OPENALEX_MAILTO")
    return {"User-Agent": f"{http.UA} mailto:{m}"} if m else {}


def strip_jats(s):
    s = re.sub(r"<jats:title>.*?</jats:title>", " ", s or "", flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def work(doi):
    """Crossref's record for a DOI, or None when Crossref does not know it."""
    try:
        r = http.fetch(f"{API}/works/{urllib.parse.quote(doi, safe='/')}", headers=_headers(), retries=3)
    except http.HttpError as e:
        if e.status == 404:
            return None
        raise
    return r.get("message")


def abstract(doi):
    w = work(doi)
    return strip_jats((w or {}).get("abstract", ""))


def resolves(doi):
    """True if doi.org knows the DOI (any registration agency), False on 404."""
    try:
        http.fetch(f"https://doi.org/api/handles/{urllib.parse.quote(doi, safe='/')}", retries=3)
        return True
    except http.HttpError as e:
        if e.status == 404:
            return False
        raise
