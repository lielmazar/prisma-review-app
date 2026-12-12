"""Decision trees for screening: an inclusion tree, then (for included records) a stage tree.

A queue's "tree" has this shape:

  {"inclusion": [node, ...],          # asked in order; answers yes / no / unclear
   "stage": [node, ...]}              # asked in order; answers yes / no

  node = {"id": "I1", "q": "...", "help": "...", "yes": outcome?, "no": outcome?}

An inclusion outcome is {"decision": "exclude", "reason": "..."}; a stage outcome is a stage code.
A missing outcome means "go to the next question". "unclear" at any inclusion question ends the
walk with the decision "unsure". Passing every inclusion question means "include". The stage tree
must end in a stage code (its last node needs both outcomes).
"""

ANSWERS = ("yes", "no", "unclear")


class TreeError(ValueError):
    pass


def evaluate(tree, path):
    """Walk `path` ({question id: answer}) through `tree`.

    Returns {"decision", "reason", "primary", "path"} where path keeps only the answers on the
    walked route, in order. Raises TreeError when an answer is missing or invalid.
    """
    walked = {}
    for node in tree["inclusion"]:
        ans = path.get(node["id"])
        if ans not in ANSWERS:
            raise TreeError(f"answer {node['id']} first")
        walked[node["id"]] = ans
        if ans == "unclear":
            return {"decision": "unsure", "reason": f"unclear at {node['id']}", "primary": None, "path": walked}
        out = node.get(ans)
        if out:
            return {"decision": out["decision"], "reason": out.get("reason", ""), "primary": None, "path": walked}
    for node in tree["stage"]:
        ans = path.get(node["id"])
        if ans not in ("yes", "no"):
            raise TreeError(f"answer {node['id']} first")
        walked[node["id"]] = ans
        out = node.get(ans)
        if out:
            return {"decision": "include", "reason": "", "primary": out, "path": walked}
    raise TreeError("the stage tree does not end in a stage")


def check(tree, stage_codes):
    """Raise TreeError if the tree is malformed for the given stage codes."""
    ids = [n["id"] for n in tree["inclusion"] + tree["stage"]]
    if len(ids) != len(set(ids)):
        raise TreeError("duplicate question ids")
    for n in tree["stage"]:
        for k in ("yes", "no"):
            if n.get(k) and n[k] not in stage_codes:
                raise TreeError(f"{n['id']}: unknown stage {n[k]}")
    last = tree["stage"][-1]
    if not (last.get("yes") and last.get("no")):
        raise TreeError("the last stage question needs both outcomes")
