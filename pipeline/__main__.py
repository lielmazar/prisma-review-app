"""The research pipeline: one command per scripted or AI step of the work plan (backend/plan_spec.py).

Run from the repository root, in AWS CloudShell or anywhere with AWS credentials for the stack:
  python -m pipeline <command> [options]          (add --local data to work on the dev server's folder)

Every command records itself in the app's job log (study/jobs/), so the homepage shows when each step last ran,
how it went and what it cost. Paid model steps stop before passing the cost cap set on the Progress page.
"""
import argparse
import sys

from pipeline import (baselines, check, deposit, enrich, export, extract, fulltext, lock, prompts_cmd, reference, screen,
                      search, verify)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pipeline", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--local", help="dev data folder instead of the stack's S3 bucket")
    common.add_argument("--bucket")
    common.add_argument("--stack", default="PrismaReviewApp")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def cmd(name, func, help_):
        p = sub.add_parser(name, parents=[common], help=help_, description=help_)
        p.set_defaults(func=func)
        return p

    cmd("check", check.run, "Check every connector (databases and models) and record the result")

    p = cmd("prompt", None, "Versioned prompts and queries: push, list, draft")
    p.add_argument("action", choices=["push", "list", "draft"])
    p.add_argument("--dir")
    p.add_argument("--note")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(func=lambda a: {"push": prompts_cmd.push, "list": prompts_cmd.list_, "draft": prompts_cmd.draft}[a.action](a))

    p = cmd("rate", screen.rate, "A model rates the candidate domain reviews through its API (the model test)")
    p.add_argument("--model", required=True)
    p.add_argument("--limit", type=int)

    cmd("known-items", reference.known_items, "Fetch the works cited by the evaluation reviews and load the known-studies queue")

    p = cmd("search", search.run, "Run a search strategy (s1-s6) and record it")
    p.add_argument("--strategy", required=True, choices=["s1", "s2", "s3", "s4", "s5", "s6"])
    p.add_argument("--model", help="strategy 5: the model that writes the query; strategy 3: the embedding model (default id 'embedding')")
    p.add_argument("--version", help="prompt or query version (default: newest)")
    p.add_argument("--rerun", action="store_true", help="the re-run three months later")
    p.add_argument("--count-only", action="store_true")
    p.add_argument("--limit", type=int, help="stop after this many works (tests only)")
    p.add_argument("--top", type=int, help="strategy 3: works kept from the ranked pool (default: mean size of strategies 1 and 2)")

    p = cmd("enrich", enrich.run, "Fill in missing abstracts from Crossref and Semantic Scholar")
    p.add_argument("--limit", type=int)

    p = cmd("samples", reference.samples, "Draw the test and development samples and load their queues")
    p.add_argument("--seed", type=int, default=20261212)
    p = cmd("extraction-sample", reference.extraction_sample, "Draw the 50 studies two people extract")
    p.add_argument("--seed", type=int, default=20261212)

    for name, coll in (("screen", False), ("collect", True)):
        p = cmd(name, (lambda a, c=coll: screen.run(a, collect_only=c)),
                "Screen titles and abstracts with a model" if not coll else "Fetch finished batch results and finish a screening run")
        p.add_argument("--model", required=True)
        p.add_argument("--repeat", type=int, default=1, choices=[1, 2, 3])
        p.add_argument("--sample", default="union", help="union (the model runs), dev-sample or test-sample")
        p.add_argument("--prompt-version")
        p.add_argument("--no-batch", action="store_true", help="send requests one by one even if the model uses batches")
        p.add_argument("--batch-size", type=int, default=5000)
        p.add_argument("--workers", type=int, default=8)
        p.add_argument("--limit", type=int)
        p.add_argument("--estimate", action="store_true", help="print the estimated cost and stop")

    p = cmd("baselines", baselines.run, "Score the two non-AI baselines on the test sample")

    p = cmd("fulltext", fulltext.run, "Retrieve open full texts of works that passed title-and-abstract screening")
    p.add_argument("--model")
    p.add_argument("--no-arxiv", action="store_true", help="skip the arXiv route (3 s per lookup)")
    p.add_argument("--retry", action="store_true", help="try again the works that had no full text")
    p.add_argument("--import", dest="import_dir", metavar="DIR", help="the manual route: PDFs named W123.pdf or 10.1000_x.pdf")
    p.add_argument("--limit", type=int)

    p = cmd("extract", extract.run, "Full-text screening and extraction by a model")
    p.add_argument("--model", required=True)
    p.add_argument("--repeat", type=int, default=1, choices=[1, 2, 3])
    p.add_argument("--prompt-version")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--limit", type=int)

    p = cmd("synthesise", extract.synthesise, "Write one run's synthesis")
    p.add_argument("--run", required=True)
    p.add_argument("--prompt-version")
    p.add_argument("--max-tokens", type=int, default=16000)
    p = cmd("synthesise-all", extract.synthesise_all, "Write the synthesis of every run that has none")
    p.add_argument("--model")
    p.add_argument("--prompt-version")
    p.add_argument("--max-tokens", type=int, default=16000)

    p = cmd("verify", verify.run, "Check cited DOIs and draw the claims to check")
    p.add_argument("--claims", type=int, default=100)
    p.add_argument("--seed", type=int, default=20261212)

    p = cmd("lock", lock.run, "Lock the human reference labels and write their hash for a public commit")
    p.add_argument("--name", default="reference")
    p.add_argument("--queues")
    p.add_argument("--out", default="hashes")
    p = cmd("freeze", lock.freeze, "Freeze the newest version of every prompt and write their hashes for a public commit")
    p.add_argument("--out", default="hashes")

    p = cmd("export", export.run, "Outcomes with bootstrap intervals, as JSON and CSV tables")
    p.add_argument("--out", default="exports")
    p.add_argument("--resamples", type=int, default=1000)

    p = cmd("deposit", deposit.run, "Build the deposit bundle for Zenodo")
    p.add_argument("--out", default="deposit")

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    main()  # a command that fails raises SystemExit with its reason; one that returns has succeeded
