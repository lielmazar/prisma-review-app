"""Retrieve the open full texts of works that pass title-and-abstract screening in any model run, trying routes in a
fixed order and logging the one that worked for each work:

  1. openalex-best       the PDF of OpenAlex's best open-access location
  2. openalex-location   PDFs of OpenAlex's other open-access locations
  3. landing-page        the PDF a landing page declares (citation_pdf_url)
  4. europepmc           the open full text in Europe PMC / PubMed Central (JATS XML), by DOI
  5. semantic-scholar    Semantic Scholar's open-access PDF (paced to its rate limit)
  6. arxiv               an arXiv copy matched by DOI or exact title (paced to one request every 3 s)
  7. manual              PDFs you fetched yourself, e.g. through a reference manager: python -m pipeline fulltext
                         --import DIR, with files named by OpenAlex ID (W123.pdf) or DOI (10.1000_x.pdf)

Only openly available copies are fetched. PDFs go to fulltext/<work>.pdf in the data bucket; text to
fulltext/<work>.txt (PDF text needs pypdf: pip install --user pypdf).
"""
import io
import os
import re
from collections import Counter

from pipeline import common
from pipeline.connectors import arxiv, europepmc, http, openalex, semanticscholar

ROUTES = ["openalex-best", "openalex-location", "landing-page", "europepmc", "semantic-scholar", "arxiv", "manual"]
META_PDF = re.compile(r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)', re.I)


def wanted(store, model=None):
    out = set()
    for r in common.items(store, "model_runs"):
        if model and r.get("model") != model:
            continue
        out |= set((store.get_json(f"study/c/model_runs/{r['id']}.out.json") or {}).get("included") or [])
    return sorted(w for w in out if w.startswith("W"))


def pdf_text(data):
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    except Exception:  # noqa: BLE001 - a damaged PDF is logged as no text
        return ""


def _pdf(url):
    data = http.fetch(url, raw=True, timeout=60, retries=2, headers={"Accept": "application/pdf"})
    return data if data.startswith(b"%PDF") else None


def candidates(w, rec, s2, args):
    """(route, how) pairs, lazily: later routes are only looked up when earlier ones failed."""
    try:
        locs = openalex.locations(w)
    except Exception:  # noqa: BLE001
        locs = []
    for route, url in locs:
        if route != "landing-page":
            yield route, ("pdf", url)
    for route, url in locs:
        if route == "landing-page":
            yield route, ("landing", url)
    doi = (rec.get("doi") or "").lower()
    if doi:
        yield "europepmc", ("europepmc", doi)
    pdf = ((s2.get(doi) or {}).get("openAccessPdf") or {}).get("url")
    if pdf:
        yield "semantic-scholar", ("pdf", pdf)
    if not getattr(args, "no_arxiv", False) and rec.get("title"):
        yield "arxiv", ("arxiv", (rec["title"], doi))


def attempt(store, w, how):
    kind, x = how
    if kind == "landing":
        html = http.fetch(x, raw=True, timeout=60, retries=2).decode("utf-8", "replace")
        m = META_PDF.search(html)
        if not m:
            return None
        kind, x = "pdf", m.group(1)
    if kind == "arxiv":
        e = arxiv.find(*x)
        if not e or not e.get("pdf"):
            return None
        kind, x = "pdf", e["pdf"]
    if kind == "europepmc":
        pmcid = europepmc.pmcid_for_doi(x)
        if not pmcid:
            return None
        text = europepmc.fulltext(pmcid)
        if len(text) < 2000:
            return None
        store.put_bytes(f"fulltext/{w}.txt", text.encode("utf-8"))
        return {"url": f"{europepmc.API}/{pmcid}/fullTextXML", "pmcid": pmcid, "text": True, "bytes": len(text)}
    data = _pdf(x)
    if not data:
        return None
    store.put_bytes(f"fulltext/{w}.pdf", data)
    txt = pdf_text(data)
    if txt:
        store.put_bytes(f"fulltext/{w}.txt", txt.encode("utf-8"))
    return {"url": x, "bytes": len(data), "text": bool(txt)}


def run(args):
    store = common.store_from(args)
    ws = wanted(store, args.model)
    st = common.state(store, "fulltext")
    log = st.get("log", {})
    recs = common.Records(store)
    if args.import_dir:
        return import_dir(store, ws, log, recs, args)
    todo = [w for w in ws if w not in log or (args.retry and log[w].get("route") == "none")][:args.limit or None]
    common.say(f"{len(ws):,} works pass title-and-abstract screening; {len(todo):,} to try")
    with common.Job(store, "fulltext", "fulltext", vars(args)) as job:
        s2 = {}
        dois = [recs.get(w)["doi"] for w in todo if (recs.get(w) or {}).get("doi")]
        if dois:
            try:
                s2 = semanticscholar.papers_by_doi(dois, fields="openAccessPdf")
            except Exception as e:  # noqa: BLE001
                common.say(f"Semantic Scholar unavailable ({e}); the other routes still run")
        for i, w in enumerate(todo, 1):
            entry = {"route": "none", "tried": []}
            for route, how in candidates(w, recs.get(w) or {}, s2, args):
                entry["tried"].append(route)
                try:
                    got = attempt(store, w, how)
                except Exception:  # noqa: BLE001 - try the next route
                    got = None
                if got:
                    entry = {"route": route, "tried": entry["tried"], **got}
                    break
            log[w] = entry
            if i % 50 == 0:
                _save(store, ws, log)
                common.say(f"  {i:,} of {len(todo):,}")
        out = _save(store, ws, log, finished=True)
        job.rec["summary"] = f"{out['got']:,} of {out['wanted']:,} full texts; routes {out['routes']}"
        common.say(job.rec["summary"])
        missing = [w for w in ws if log.get(w, {}).get("route", "none") == "none"]
        if missing:
            path = "fulltext_missing.csv"
            with open(path, "w", encoding="utf-8") as f:
                f.write("openalex_id,doi,title\n")
                for w in missing:
                    r = recs.get(w) or {}
                    f.write(f"{w},{r.get('doi', '')},\"{(r.get('title') or '').replace(chr(34), chr(39))}\"\n")
            common.say(f"{len(missing):,} still without a full text: listed in {path} for the manual route")


def import_dir(store, ws, log, recs, args):
    """The manual route: PDFs fetched by hand, named by OpenAlex ID or DOI (slashes as underscores)."""
    by_doi = {((recs.get(w) or {}).get("doi") or "").lower().replace("/", "_"): w for w in ws}
    n = 0
    with common.Job(store, "fulltext", "fulltext --import", vars(args)) as job:
        for fn in sorted(os.listdir(args.import_dir)):
            if not fn.lower().endswith(".pdf"):
                continue
            stem = fn[:-4]
            w = stem if stem in ws else by_doi.get(stem.lower())
            if not w:
                common.say(f"  {fn}: not a work that needs a full text; skipped")
                continue
            data = open(os.path.join(args.import_dir, fn), "rb").read()
            if not data.startswith(b"%PDF"):
                common.say(f"  {fn}: not a PDF; skipped")
                continue
            store.put_bytes(f"fulltext/{w}.pdf", data)
            txt = pdf_text(data)
            if txt:
                store.put_bytes(f"fulltext/{w}.txt", txt.encode("utf-8"))
            log[w] = {"route": "manual", "file": fn, "bytes": len(data), "text": bool(txt)}
            n += 1
        out = _save(store, ws, log, finished=True)
        job.rec["summary"] = f"{n} PDFs imported by hand; {out['got']:,} of {out['wanted']:,} full texts"
        common.say(job.rec["summary"])


def _save(store, ws, log, finished=False):
    got = [w for w in ws if log.get(w, {}).get("route", "none") != "none"]
    routes = Counter(log[w]["route"] for w in ws if w in log)
    out = {"wanted": len(ws), "got": len(got), "routes": {r: routes[r] for r in ROUTES + ["none"] if routes[r]},
           "log": log, "finished": common.study.now() if finished else None}
    common.save_state(store, "fulltext", out)
    return out
