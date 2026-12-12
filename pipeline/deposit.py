"""Build the deposit bundle for Zenodo: everything the paper's numbers come from, with reviewers pseudonymised.

The zip holds study records, locks, prompt versions, search IDs, model-run outputs, pipeline states, exports,
queue settings, records and decisions (reviewer e-mail addresses and account ids replaced by R1, R2, ... and AI
raters by their model names), the code commit, and a MANIFEST with the SHA-256 of every file. Full-text PDFs are
left out (publishers' copyright); their routes are in the full-text log. Upload the zip to Zenodo yourself and
record its DOI on the deposit item of the Progress page.
"""
import hashlib
import io
import json
import os
import subprocess
import time
import zipfile

from pipeline import common

PREFIXES = ["study/", "queues/"]


def pseudonymise(obj, names):
    if isinstance(obj, dict):
        return {k: pseudonymise(v, names) for k, v in obj.items()}
    if isinstance(obj, list):
        return [pseudonymise(v, names) for v in obj]
    if isinstance(obj, str) and ("@" in obj or obj in names):
        if obj not in names:
            names[obj] = f"R{len(set(names.values())) + 1}"
        return names[obj]
    return obj


def run(args):
    store = common.store_from(args)
    names = {}
    for q in ("domain-reviews", "known-items", "test-sample", "dev-sample", "extraction-reference"):
        for k in store.list_keys(f"queues/{q}/decisions/"):
            sub = k.split("/")[3]
            if sub.startswith("ai-"):
                continue
            names.setdefault(sub, f"R{len(set(names.values())) + 1}")
            email = (store.get_json(k) or {}).get("reviewer")
            if email:
                names.setdefault(email, names[sub])
    with common.Job(store, "deposit", "deposit", vars(args)) as job:
        buf = io.BytesIO()
        manifest = []
        try:
            commit = subprocess.run(["git", "-C", common.ROOT, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        except OSError:
            commit = ""
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for pre in PREFIXES:
                for k in store.list_keys(pre):
                    if not k.endswith(".json") or "/design_aid/" in k:
                        continue
                    obj = pseudonymise(store.get_json(k), names)
                    path = "/".join(names.get(p, p) for p in k.split("/"))
                    data = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
                    z.writestr(path, data)
                    manifest.append(f"{hashlib.sha256(data).hexdigest()}  {path}")
            readme = (f"PRISMA review data and code\nBuilt {common.study.now()} from commit {commit or 'unknown'} of "
                      "https://github.com/lielmazar/prisma-review-app\nReviewers are pseudonymised (R1, R2, ...).\n"
                      "Full-text PDFs are not included; fulltext routes are in study/pipeline/fulltext.json.\n")
            z.writestr("README.txt", readme)
            z.writestr("MANIFEST.sha256", "\n".join(sorted(manifest)) + "\n")
        data = buf.getvalue()
        name = f"prisma-review-deposit-{time.strftime('%Y%m%d')}.zip"
        os.makedirs(args.out, exist_ok=True)
        open(os.path.join(args.out, name), "wb").write(data)
        store.put_bytes(f"deposit/{name}", data)
        job.rec["summary"] = f"{name}: {len(manifest):,} files, {len(data) / 1e6:.1f} MB, SHA-256 {hashlib.sha256(data).hexdigest()[:12]}…"
        common.say(job.rec["summary"] + f"\nSaved to {args.out}/ and to the data bucket (deposit/). Upload it to Zenodo and record the DOI on the deposit item of the Progress page.")
