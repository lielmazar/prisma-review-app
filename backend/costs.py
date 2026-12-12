"""Cost estimates for the AI steps, from list prices and stated assumptions.

Prices are USD per million tokens, read on 12 Dec 2026:
  Claude Sonnet 5.5, Claude API: $2 input, $10 output, $0.10 cache hit; Batch API half price
    (https://platform.claude.com/docs/en/about-claude/pricing).
  Qwen3 Next 80B A3B on Amazon Bedrock, US East: $0.15 input, $1.20 output (on-demand)
  DeepSeek v3.2 on Amazon Bedrock, US East: $0.62 input, $1.85 output (on-demand)
    (https://aws.amazon.com/bedrock/pricing/).
  Cohere Embed on Bedrock: $0.10 per million tokens (the page's pricing example).
The proprietary model is priced as Sonnet 5.5 through the Batch API with the prompt cached; the open-weight
model as Qwen3 Next (low) to DeepSeek v3.2 (high), on demand, without caching. Change PRICES when the models
are chosen; the estimates follow.
"""

PRICES = {
    "proprietary": {"name": "Claude Sonnet 5.5 (Batch API, prompt cached)", "in": 1.00, "out": 5.00, "cache_hit": 0.05},
    "open_low": {"name": "Qwen3 Next 80B A3B on Bedrock", "in": 0.15, "out": 1.20, "cache_hit": 0.15},
    "open_high": {"name": "DeepSeek v3.2 on Bedrock", "in": 0.62, "out": 1.85, "cache_hit": 0.62},
    "embed": {"name": "Cohere Embed on Bedrock", "in": 0.10},
    "fable": {"name": "Claude Fable 5.2 (API list price)", "in": 8.00, "out": 40.00, "cache_hit": 0.20},
}

ASSUME = {
    "pool": 150_000,            # records in the broad pool of strategy 6; the pilot broad filter returned 150,956 (set the real count in Study facts)
    "other_new": 25_000,        # records the other five strategies add to the union
    "prompt_tokens": 6_000,     # frozen screening prompt: criteria, both trees, in-scope lists, output format
    "record_tokens": 350,       # title and abstract
    "screen_out_tokens": 150,   # tree answers as JSON, a short quote for each yes
    "fulltext_records": 3_000,  # records passing title-and-abstract screening, per pass
    "fulltext_tokens": 12_000,  # one paper's text
    "extract_out_tokens": 1_000,
    "synthesis_in_tokens": 600_000,   # extracted records of one run's included studies, stage by stage
    "synthesis_out_tokens": 35_000,
    "runs_per_model": 18,       # 6 strategies x 3 repeats; screening is done once per record and repeat
    "repeats": 3,
    "models": 2,
    "dev_records": 200, "dev_revisions": 10,
    "rating_records": 254, "manual_tokens": 6_000, "rating_out_tokens": 400,
}


def _cost(p, tin=0, tout=0, cached=0):
    return (tin * p["in"] + tout * p.get("out", 0) + cached * p.get("cache_hit", p["in"])) / 1e6


def estimate(pool=None):
    """Estimated cost in USD of each AI step, for the proprietary model and the open model (low, high)."""
    a = dict(ASSUME)
    if pool:
        a["pool"] = int(pool)
    n = a["pool"] + a["other_new"]
    P, L, H = PRICES["proprietary"], PRICES["open_low"], PRICES["open_high"]

    def both(fn):
        p, lo, hi = fn(P), fn(L), fn(H)
        return {"proprietary": round(p, 2), "open_low": round(lo, 2), "open_high": round(hi, 2),
                "low": round(p + lo, 2), "high": round(p + hi, 2)}

    screen = lambda pr: a["repeats"] * _cost(pr, tin=n * a["record_tokens"], tout=n * a["screen_out_tokens"],
                                             cached=n * a["prompt_tokens"])
    fulltext = lambda pr: a["repeats"] * _cost(pr, tin=a["fulltext_records"] * a["fulltext_tokens"],
                                               tout=a["fulltext_records"] * a["extract_out_tokens"],
                                               cached=a["fulltext_records"] * a["prompt_tokens"])
    synth = lambda pr: a["runs_per_model"] * _cost(pr, tin=a["synthesis_in_tokens"], tout=a["synthesis_out_tokens"])
    dev = lambda pr: _cost(pr, tin=a["dev_records"] * a["dev_revisions"] * a["record_tokens"],
                           tout=a["dev_records"] * a["dev_revisions"] * a["screen_out_tokens"],
                           cached=a["dev_records"] * a["dev_revisions"] * a["prompt_tokens"])
    rating = lambda pr: _cost(pr, tin=a["rating_records"] * a["record_tokens"], tout=a["rating_records"] * a["rating_out_tokens"],
                              cached=a["rating_records"] * a["manual_tokens"])
    query = lambda pr: _cost(pr, tin=10_000, tout=2_000)
    out = {
        "rating": both(rating),
        "embed": {"low": round(_cost(PRICES["embed"], tin=n * 400), 2), "high": round(_cost(PRICES["embed"], tin=n * 400), 2)},
        "query": both(query),
        "prompt": both(dev),
        "screen": both(screen),
        "fulltext": both(fulltext),
        "synthesis": both(synth),
    }
    out["total"] = {"low": round(sum(v["low"] for v in out.values()), 0), "high": round(sum(v["high"] for v in out.values()), 0)}
    out["assumptions"] = a
    out["prices"] = PRICES
    return out


def fmt(v):
    lo, hi = v["low"], v["high"]
    if hi < 1:
        return "< $1"
    if abs(hi - lo) < 0.5 or hi < 5:
        return f"~${hi:,.0f}"
    return f"${lo:,.0f}–{hi:,.0f}"
