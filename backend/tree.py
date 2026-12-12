"""Decision trees for screening (version 2): an eligibility tree, then a stage tree for included records.

  tree = {"inclusion": [step, ...], "stage": [node, ...]}

An eligibility step is a question {"id", "q", "help", "list"?, "exclude_on": "no"|"yes", "reason"}, answered
yes, no or unclear, or a group {"group", "reason", "questions": [question, ...]} whose questions are asked in
order until one is answered yes. Rules:

- the answer named in exclude_on ends the walk: the record is excluded for that step's reason;
- unclear never ends the walk: the next question is asked, so a later certain exclusion still counts;
- a group is satisfied by its first yes; all no excludes for the group's reason; otherwise it stays unclear;
- after the last step: any unclear makes the record unsure, else it is included and the stage tree follows.

Stage nodes {"id", "q", "help", "yes": STAGE?, "no": STAGE?} are answered yes or no; the first outcome reached
sets the primary stage, and the last node must have both outcomes.
"""

ANSWERS = ("yes", "no", "unclear")


class TreeError(ValueError):
    pass


def questions(tree):
    """Every question in asking order, groups flattened."""
    out = []
    for s in tree["inclusion"]:
        out += s["questions"] if "group" in s else [s]
    return out + list(tree["stage"])


def evaluate(tree, path):
    """Walk `path` ({question id: answer}) through `tree`.

    Returns {"decision", "reason", "primary", "path", "unclear"}; path keeps only the answers on the walked
    route, in asking order. Raises TreeError naming the next question when an answer is missing or invalid.
    """
    walked, unclear = {}, []

    def ask(node, allowed=ANSWERS):
        ans = path.get(node["id"])
        if ans not in allowed:
            raise TreeError(f"answer {node['id']} next ({' / '.join(allowed)}): {node['q']}")
        walked[node["id"]] = ans
        return ans

    def done(decision, reason="", primary=None):
        return {"decision": decision, "reason": reason, "primary": primary, "path": walked, "unclear": unclear}

    for step in tree["inclusion"]:
        if "group" in step:
            answers = {}
            for qn in step["questions"]:
                answers[qn["id"]] = ask(qn)
                if answers[qn["id"]] == "yes":
                    break
            if "yes" in answers.values():
                continue  # an earlier unclear in the group is settled by this yes
            if all(a == "no" for a in answers.values()):
                return done("exclude", step["reason"])
            unclear += [k for k, a in answers.items() if a == "unclear"]
            continue
        a = ask(step)
        if a == step["exclude_on"]:
            return done("exclude", step["reason"])
        if a == "unclear":
            unclear.append(step["id"])
    if unclear:
        return done("unsure", "unclear at " + ", ".join(unclear))
    for node in tree["stage"]:
        a = ask(node, ("yes", "no"))
        if node.get(a):
            return done("include", "", node[a])
    raise TreeError("the stage tree does not end in a stage")


def check(tree, stage_codes, lists=None):
    """Raise TreeError if the tree is malformed for the given stage codes (and lists, when given)."""
    ids = [q["id"] for q in questions(tree)]
    if len(ids) != len(set(ids)):
        raise TreeError("duplicate question ids")
    for s in tree["inclusion"]:
        for qn in (s["questions"] if "group" in s else [s]):
            if "group" not in s and s.get("exclude_on") not in ("yes", "no"):
                raise TreeError(f"{qn['id']}: exclude_on must be yes or no")
            if lists is not None and qn.get("list") and qn["list"] not in lists:
                raise TreeError(f"{qn['id']}: unknown list {qn['list']}")
    for n in tree["stage"]:
        for k in ("yes", "no"):
            if n.get(k) and n[k] not in stage_codes:
                raise TreeError(f"{n['id']}: unknown stage {n[k]}")
    last = tree["stage"][-1]
    if not (last.get("yes") and last.get("no")):
        raise TreeError("the last stage question needs both outcomes")
