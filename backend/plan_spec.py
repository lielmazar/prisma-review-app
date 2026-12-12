"""The work plan: one list of work items, read by the homepage, the slide deck and the pipeline scripts.

Each item says who does it (human, script or AI), how long it takes relative to the others (size), what it waits
for (after), how to do it (how: a page of this app or a pipeline command), which paper sections it feeds, and,
for AI items, which cost estimate applies (costs.py). Positions on the timeline are computed from size and after,
so the chart has no dates: items in one column can run in parallel.

  python -m backend.plan_spec            prints the plan with positions and cost estimates as JSON (for the deck)
"""
import json
import sys

try:
    from . import costs
except ImportError:  # run as a script
    import costs

ACTORS = {"human": "Human", "script": "Script", "ai": "AI"}

PHASES = ["Set-up", "Reference set", "Searches and samples", "Lock and prompt", "Model runs", "Evaluation", "Reporting"]

# id, phase, title, actors, size, after, how, paper sections, cost key
ITEMS = [
    ("access", "Set-up", "Turn on model access and store the API keys", ["human"], 1, [],
     "AWS console: Bedrock model access; Secrets Manager (prisma-review/*). Then: python -m pipeline check", ["3.6"], None),
    ("screener", "Set-up", "Add the researchers to the app (two screen each record)", ["human"], 1, [],
     "scripts/add_user.sh <email> (in CloudShell); Cognito e-mails each person a temporary password", ["Title page", "CRediT"], None),
    ("models", "Set-up", "Choose the two models and record their exact versions", ["human"], 1, [],
     "Study records: Models", ["3.6"], None),

    ("domain", "Reference set", "Two people confirm and reconcile the 254 candidate domain reviews", ["human"], 3, ["screener"],
     "Screening: Candidate domain reviews", ["4.1"], None),
    ("ai-rating", "Reference set", "AI raters rate the 254 candidate reviews (model test)", ["ai"], 2, ["models"],
     "MCP connector per AI rater account, or: python -m pipeline rate --model <id>", ["3.5", "4.4"], "rating"),
    ("split", "Reference set", "Split the confirmed reviews into seed and evaluation halves", ["script"], 1, ["domain"],
     "Study records: Split (draws once, with a recorded seed)", ["4.1"], None),
    ("cited", "Reference set", "Fetch the works cited by the evaluation reviews", ["script"], 1, ["split"],
     "python -m pipeline known-items", ["4.1"], None),
    ("known", "Reference set", "Two people screen the cited works (the known studies)", ["human"], 2, ["cited"],
     "Screening: Known studies", ["4.1", "4.3"], None),
    ("nominate", "Reference set", "Nominate known studies for stages with fewer than 20", ["human"], 2, ["split"],
     "Study records: Nominations; close nominations on this item when every thin stage has had its turn", ["4.1"], None),

    ("queries", "Searches and samples", "Write the Boolean, keyword-topic and broad-filter queries on the seed reviews", ["human"], 2, ["split"],
     "prompts/queries/*.txt, then: python -m pipeline prompt push", ["3.3"], None),
    ("search", "Searches and samples", "Run the database searches: strategies 1, 2, 4 and 6", ["script"], 1, ["queries", "access"],
     "python -m pipeline search --strategy s1 (s2, s4, s6)", ["3.3", "4.1"], None),
    ("cap", "Searches and samples", "Set the cost cap from the size of the broad pool", ["human"], 1, ["search"],
     "Record the cost cap on this item; the pool size comes from strategy 6", ["3.6"], None),
    ("llm-query", "Searches and samples", "Each model writes its own query (strategy 5)", ["ai"], 1, ["models", "split"],
     "python -m pipeline search --strategy s5 --model <id>", ["3.3"], "query"),
    ("semantic", "Searches and samples", "Embed and rank the pool (strategy 3)", ["ai"], 2, ["search"],
     "python -m pipeline search --strategy s3", ["3.3"], "embed"),
    ("enrich", "Searches and samples", "Fill in missing abstracts from Crossref and Semantic Scholar", ["script"], 2, ["search"],
     "python -m pipeline enrich", ["3.7", "4.5"], None),
    ("samples", "Searches and samples", "Draw the test sample (1,000) and the development sample (200)", ["script"], 1,
     ["enrich", "semantic", "llm-query", "cap"], "python -m pipeline samples", ["3.4"], None),
    ("dev", "Searches and samples", "Two people screen the development sample", ["human"], 1, ["samples"],
     "Screening: Development sample", ["3.6"], None),
    ("test", "Searches and samples", "Two people screen the test sample", ["human"], 3, ["samples"],
     "Screening: Test sample", ["4.1", "4.4"], None),

    ("lock", "Lock and prompt", "Lock the human reference set and publish its hash", ["script"], 1,
     ["known", "test", "dev", "nominate"], "python -m pipeline lock; then commit the hash file (Files, on this item) to the public GitHub repository and record the commit here", ["3.4"], None),
    ("prompt", "Lock and prompt", "Develop the screening prompt on the development sample", ["ai", "human"], 2, ["lock", "models"],
     "prompts/screening.md; python -m pipeline screen --sample dev-sample; read the misses; revise; record the final version on this item", ["3.6"], "prompt"),
    ("freeze", "Lock and prompt", "Freeze the prompts and publish their hashes", ["script"], 1, ["prompt"],
     "python -m pipeline freeze; then commit the hash file (Files, on this item) to the public GitHub repository and record the commit here", ["3.6"], None),
    ("extract-ref", "Lock and prompt", "Draw 50 included studies; two people extract them; lock their labels", ["script", "human"], 2, ["test"],
     "python -m pipeline extraction-sample; Screening: Extraction reference; python -m pipeline lock --name extraction --queues extraction-reference",
     ["4.4"], None),

    ("screen", "Model runs", "Screen titles and abstracts: 6 strategies × 2 models × 3 repeats", ["ai"], 3, ["freeze"],
     "python -m pipeline screen --model <id> --repeat 1 (2, 3); then: collect", ["4.2", "4.3", "4.4"], "screen"),
    ("baselines", "Model runs", "Score the two non-AI baselines", ["script"], 1, ["lock"],
     "python -m pipeline baselines", ["4.4"], None),
    ("fulltext", "Model runs", "Retrieve the full texts of records that pass, logging each route", ["script"], 1, ["screen"],
     "python -m pipeline fulltext --model <id>", ["3.7", "4.5"], None),
    ("ft-extract", "Model runs", "Screen the full texts and extract the data", ["ai"], 2, ["fulltext", "extract-ref"],
     "python -m pipeline extract --model <id> --repeat 1 (2, 3)", ["4.2", "4.4"], "fulltext"),
    ("synthesis", "Model runs", "Write the stage-by-stage synthesis of each run", ["ai"], 1, ["ft-extract"],
     "python -m pipeline synthesise --run <id>", ["4.4", "5"], "synthesis"),
    ("rerun", "Model runs", "Re-run strategies 1–3 at least three months after the first searches", ["script", "ai"], 1, ["screen"],
     "python -m pipeline search --strategy s1 --rerun (s2, s3)", ["4.5"], "embed"),

    ("verify", "Evaluation", "Check every cited DOI and draw the sample of claims", ["script"], 1, ["synthesis"],
     "python -m pipeline verify", ["4.4"], None),
    ("claims", "Evaluation", "Check the sampled claims against their sources", ["human"], 2, ["verify"],
     "Study records: Synthesis claims", ["4.4"], None),
    ("write", "Evaluation", "Write the review and the discussion", ["human"], 3, ["synthesis"],
     "The paper draft (link at the top of the Progress page); tick it on this item when done", ["5", "6", "7"], None),
    ("outcomes", "Evaluation", "Compute the outcomes with bootstrap intervals and export the tables", ["script"], 1,
     ["claims", "rerun", "baselines", "extract-ref", "ai-rating"], "python -m pipeline export (Outcomes page shows them live)",
     ["4.2", "4.3", "4.4", "4.5"], None),

    ("deposit", "Reporting", "Build the deposit bundle and deposit it on Zenodo", ["script", "human"], 1, ["outcomes", "write"],
     "python -m pipeline deposit; download the zip (Files, on this item), upload it to Zenodo and record its DOI here", ["Data availability"], None),
    ("submit", "Reporting", "Submit to Renewable and Sustainable Energy Reviews", ["human"], 1, ["deposit"],
     "Journal submission system; record the date on this item", ["—"], None),
]

ITEM_IDS = [i[0] for i in ITEMS]
# Items whose pipeline commands start by themselves when what they wait for is done (backend/auto.py).
AUTO_ITEMS = {"access", "split", "cited", "search", "llm-query", "semantic", "enrich", "samples", "lock", "freeze",
              "extract-ref", "screen", "baselines", "fulltext", "ft-extract", "synthesis", "rerun", "verify", "outcomes", "deposit"}


def layout():
    """Start and end column of every item: an item starts when the last item it waits for ends."""
    end, out = {}, []
    for iid, phase, title, actors, size, after, how, paper, cost in ITEMS:
        missing = [a for a in after if a not in end]
        if missing:
            raise ValueError(f"{iid} waits for {missing}, which come later in the list")
        start = max((end[a] for a in after), default=0)
        end[iid] = start + size
        out.append({"id": iid, "phase": phase, "title": title, "actors": actors, "start": start, "end": start + size,
                    "after": after, "how": how, "paper": paper, "cost_key": cost, "auto": iid in AUTO_ITEMS})
    return out


def critical_path(items):
    by = {x["id"]: x for x in items}
    last = max(items, key=lambda x: x["end"])
    path = [last["id"]]
    while by[path[-1]]["after"]:
        cur = by[path[-1]]
        path.append(max(cur["after"], key=lambda a: by[a]["end"]))
    return list(reversed(path))


def with_costs(pool=None):
    est = costs.estimate(pool)
    items = layout()
    for x in items:
        if x["cost_key"]:
            v = est[x["cost_key"]]
            x["cost"] = {"low": v["low"], "high": v["high"], "label": costs.fmt(v)}
    tot = {"low": round(sum(x["cost"]["low"] for x in items if x.get("cost")), -1),
           "high": round(sum(x["cost"]["high"] for x in items if x.get("cost")), -1)}
    return {"items": items, "columns": max(x["end"] for x in items), "phases": PHASES, "actors": ACTORS,
            "critical_path": critical_path(items),
            "cost_total": {**tot, "label": costs.fmt(tot)},
            "assumptions": est["assumptions"], "prices": est["prices"]}


if __name__ == "__main__":
    pool = int(sys.argv[1]) if len(sys.argv) > 1 else None
    json.dump(with_costs(pool), sys.stdout, indent=1, ensure_ascii=False)
