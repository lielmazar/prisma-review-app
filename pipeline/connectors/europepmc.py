"""Europe PMC: the open full text (JATS XML from PubMed Central) of a work, found by DOI. Paced to 5 requests/s."""
import re
import urllib.parse

from . import http

API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PACER = http.Pacer(0.2)


def pmcid_for_doi(doi):
    """The PMC id of an open-access record with this DOI, or None."""
    q = urllib.parse.quote(f'DOI:"{doi}"')
    r = http.fetch(f"{API}/search?query={q}&format=json&resultType=lite&pageSize=5", pacer=PACER, retries=3)
    for x in (r.get("resultList") or {}).get("result", []):
        if x.get("pmcid") and x.get("isOpenAccess") == "Y" and (x.get("doi") or "").lower() == doi.lower():
            return x["pmcid"]
    return None


def fulltext(pmcid):
    """Plain text of the article body from its JATS XML."""
    xml = http.fetch(f"{API}/{pmcid}/fullTextXML", raw=True, pacer=PACER, retries=3).decode("utf-8", "replace")
    body = re.search(r"<body[^>]*>(.*)</body>", xml, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", body.group(1) if body else xml)
    return re.sub(r"\s+", " ", text).strip()
