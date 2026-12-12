"""Retrieve the open full texts of works that pass title-and-abstract screening in any model run, and log the
route of each: OpenAlex's best open-access location, its other locations, then Semantic Scholar's open PDF.
Only openly available copies are fetched. PDFs go to fulltext/<work>.pdf in the data bucket; their text, when
pypdf is installed (pip install --user pypdf), to fulltext/<work>.txt.
"""
import io
from collections import Counter

from pipeline import common
from pipeline.connectors import http, openalex, semanticscholar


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


def run(args):
    store = common.store_from(args)
    ws = wanted(store, args.model)
    st = common.state(store, "fulltext")
    log = st.get("log", {})
    recs = common.Records(store)
    todo = [w for w in ws if w not in log][:args.limit or None]
    common.say(f"{len(ws):,} works pass title-and-abstract screening; {len(todo):,} not tried yet")
    with common.Job(store, "fulltext", "fulltext", vars(args)) as job:
        s2 = {}
        dois = [recs.get(w)["doi"] for w in todo if (recs.get(w) or {}).get("doi")]
        if dois:
            try:
                s2 = semanticscholar.papers_by_doi(dois, fields="openAccessPdf")
            except Exception as e:  # noqa: BLE001
                common.say(f"Semantic Scholar unavailable ({e}); trying OpenAlex links only")
        for i, w in enumerate(todo, 1):
            routes = openalex.locations(w)
            doi = ((recs.get(w) or {}).get("doi") or "").lower()
            pdf = ((s2.get(doi) or {}).get("openAccessPdf") or {}).get("url")
            if pdf:
                routes.append(("semantic-scholar", pdf))
            entry = {"route": "none", "tried": len(routes)}
            for route, url in routes:
                try:
                    data = http.fetch(url, raw=True, timeout=60, retries=2, headers={"Accept": "application/pdf"})
                except Exception:  # noqa: BLE001 - try the next route
                    continue
                if not data.startswith(b"%PDF"):
                    continue
                store.put_bytes(f"fulltext/{w}.pdf", data)
                txt = pdf_text(data)
                if txt:
                    store.put_bytes(f"fulltext/{w}.txt", txt.encode("utf-8"))
                entry = {"route": route, "url": url, "bytes": len(data), "text": bool(txt)}
                break
            log[w] = entry
            if i % 50 == 0:
                _save(store, ws, log)
                common.say(f"  {i:,} of {len(todo):,}")
        out = _save(store, ws, log, finished=True)
        job.rec["summary"] = f"{out['got']:,} of {out['wanted']:,} full texts; routes {out['routes']}"
        common.say(job.rec["summary"])


def _save(store, ws, log, finished=False):
    got = [w for w in ws if log.get(w, {}).get("route", "none") != "none"]
    out = {"wanted": len(ws), "got": len(got), "routes": dict(Counter(log[w]["route"] for w in ws if w in log)),
           "log": log, "finished": common.study.now() if finished else None}
    common.save_state(store, "fulltext", out)
    return out
