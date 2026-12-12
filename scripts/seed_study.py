"""Seed the study records with the decisions taken so far and the link to the paper draft.
Idempotent: decision items get fixed ids, so running it again overwrites them with the same text.

  python scripts/seed_study.py [--local data] [--paper-url URL]
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from backend.store import LocalStore, S3Store  # noqa: E402

DAY = "2026-12-12"
DECISIONS = [
    ("second-screener", "Second human screener", "Not yet named. Every human step needs two people.", "open"),
    ("snapshot", "Snapshot and search window", "The first OpenAlex snapshot after the reference set is locked; all six search strategies run within 7 days.", "adopted"),
    ("no-registration", "No OSF registration",
     "The protocol is not registered on OSF. Instead, the SHA-256 hashes of the locked human reference set and of the frozen "
     "prompts are committed to the public GitHub repository before any test run, and data and code are deposited on Zenodo "
     "at submission. Decided on 12 Dec 2026.", "adopted"),
    ("boundary-fuels", "Bio-alcohols, biogas and biomethane",
     "Bio-alcohols count only as, or in, blends with hydrocarbon fuels, or as precursors such as alcohol-to-jet feed. "
     "Biogas and biomethane are excluded only when made for heat, power or the gas grid; upgraded or liquefied for transport, "
     "used in engines, or reformed to syngas for fuel synthesis, they are in scope. Narrowed on 12 Dec 2026.", "changed"),
    ("models", "Models under test", "At least two model families: one proprietary and one with open weights; exact versions, "
     "temperature 0 and a fixed seed where possible. The models themselves are chosen during prompt development.", "adopted"),
    ("cost-cap", "Cost cap", "Set once the broad pool of strategy 6 has been counted. The drafted broad filter counts 248,659 records "
     "(12 Dec 2026); at that size all AI steps are estimated at about US$2,310 to 4,940 at list prices of that date, most of it "
     "title-and-abstract screening. A narrower filter (fuel terms within 12 fuel topics, 159,124 records) would cost about US$1,630 to 3,420.", "open"),
    ("query-drafts", "Search query drafts", "Drafts of the strategy 1, 2, 3 and 6 queries were written from the earlier IASH pipeline's term "
     "lists (prompts/queries/). They are checked and revised on the seed reviews before they are pushed and run.", "open"),
    ("sample-sizes", "Sample sizes", "Test sample 1,000 records; development sample 200; extraction reference 50 studies.", "adopted"),
    ("dates-types", "Dates and study types", "2010 to the snapshot date; preprints excluded among primary studies.", "adopted"),
    ("fn-weight", "Weight of a missed study", "A missed study counts 10 times a false inclusion in the cost-weighted MCC.", "adopted"),
    ("freeze", "Prompt freeze rule", "Freeze when sensitivity on the development sample reaches 0.95, or after 10 revisions.", "adopted"),
    ("nominations", "Expert-nominated studies", "For any stage with fewer than 20 known studies, the two reviewers nominate further studies before any search runs.", "adopted"),
    ("engine-reviews", "General engine and combustion reviews", "Counted only when the abstract names sustainable fuels.", "adopted"),
    ("trees", "Value-chain stages and decision trees",
     "Production split by the step that makes the final fuel (chemical, biochemical, thermochemical); feedstock not tied to one "
     "route counts as system level; eligibility and stage asked as two decision trees with in-scope lists.", "adopted"),
    ("ai-raters", "AI raters and the design aid",
     "Independent AI raters rate the candidate reviews through the MCP server with a self-contained manual; Claude's own draft "
     "classification is a design aid, not a rating.", "adopted"),
    ("rating-test", "AI ratings as a model test",
     "Every model tested also rates the 254 candidate reviews with the manual frozen before any human decision is revealed; "
     "scored against the humans' agreed decision for each record and each tree question.", "adopted"),
    ("duplicates", "Duplicate records merged",
     "15 records that repeated another (same DOI, or a preprint, repository copy, supporting file or copy without a DOI of the "
     "same paper) were merged, keeping the published version: 2,181 unique records, 194 in scope, 60 boundary cases.", "adopted"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local")
    ap.add_argument("--bucket")
    ap.add_argument("--stack", default="PrismaReviewApp")
    ap.add_argument("--paper-url")
    a = ap.parse_args()
    if a.local:
        store = LocalStore(a.local)
    else:
        from scripts.load_queue import bucket_from_stack
        store = S3Store(a.bucket or bucket_from_stack(a.stack))
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for i, (iid, title, text, status) in enumerate(DECISIONS, 1):
        key = f"study/c/decision_log/{iid}.json"
        old = store.get_json(key) or {}
        store.put_json(key, {"id": iid, "title": title, "text": text, "date": DAY, "status": status,
                             "created": old.get("created") or f"{DAY}T00:00:{i:02d}Z", "updated": ts, "by": "seed_study.py"})
    if a.paper_url:
        s = store.get_json("study/settings.json", {})
        s["paper_url"] = a.paper_url
        store.put_json("study/settings.json", s)
    print(f"{len(DECISIONS)} decisions written" + (", paper link set" if a.paper_url else ""))


if __name__ == "__main__":
    main()
