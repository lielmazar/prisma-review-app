"""Save a Markdown file as the next version of the research protocol in the app (the Protocol page).

  python scripts/load_protocol.py protocol/imported-2026-12-12.md --by you@example.org --note "Imported from the draft"

Refuses if the protocol has changed since the version given with --base (default: the version it starts from is 0,
so a first import cannot overwrite anything).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from backend import protocol  # noqa: E402
from pipeline import common  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("path")
ap.add_argument("--by", required=True, help="the researcher the version is recorded under")
ap.add_argument("--note", required=True)
ap.add_argument("--base", type=int, default=0)
ap.add_argument("--local")
ap.add_argument("--bucket")
ap.add_argument("--stack", default="PrismaReviewApp")
a = ap.parse_args()
store = common.store_from(a)
v = protocol.update(store, {"sub": "import", "email": a.by, "researcher": True},
                    {"base_version": a.base, "markdown": open(a.path, encoding="utf-8").read(), "note": a.note}, via="import")
print(f"protocol version {v['version']} saved ({v['chars']:,} characters, SHA-256 {v['sha256'][:12]}…)")
