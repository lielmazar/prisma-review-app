"""Builds the queue settings for the primary-study queues of the reference set and the extraction reference:
known-items (works cited by the evaluation reviews), test-sample (1,000), dev-sample (200) and
extraction-reference (50 included studies, two extractors). Records are loaded later with scripts/load_queue.py
once they exist; until then each queue is loaded with no records so the homepage shows it.
Run: python queues/primary-studies/build_queues.py"""
import copy
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("dr", os.path.join(HERE, "..", "domain-reviews", "build_queue.py"))
dr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dr)


def primary_tree():
    t = copy.deepcopy(dr.TREE)
    t["version"] = "2-primary"
    q1 = t["inclusion"][0]
    q1.update({"q": "Is the record a primary research article or conference paper that reports an ML application with data?",
               "help": "Original research with its own data or simulations. Not: review, meta-analysis, bibliometric study, "
                       "editorial, thesis, patent, preprint, erratum.",
               "reason": "EX-TYPE: not a primary study"})
    def fix(node):
        for k in ("q", "help"):
            if k in node:
                node[k] = node[k].replace("does the review study one", "is it studied").replace("the review", "the study").replace("The review", "The study").replace("a review", "a study")
    for n in t["inclusion"]:
        fix(n)
        for m in n.get("questions", []):
            fix(m)
    for n in t["stage"]:
        fix(n)
    t["inclusion"][1]["q"] = "Is a data-driven ML or AI model central to the study?"
    t["inclusion"][3]["questions"][0]["help"] = "See list F, and list R for routes. For studies of properties, use or supply, answer from the fuel studied."
    return t


def screening(title, description, order_key):
    q = copy.deepcopy(dr.QUEUE)
    q.update({"title": title, "description": description, "tree": primary_tree(), "order_key": order_key,
              "ai_raters": False, "created": "2026-12-12", "revised": "2026-12-12: first version"})
    q["fields"]["stage"]["help"] = "stages besides the primary that the study covers in depth"
    return q


EXTRACT_FIELDS = [
    {"name": "fuel", "label": "Fuel and production route", "help": "Fuel type and the route that makes it", "required": True},
    {"name": "stage", "label": "Primary value-chain stage", "type": "single", "options": dr.STAGES, "required": True},
    {"name": "secondary", "label": "Secondary stages", "help": "Other stages the study covers in depth"},
    {"name": "task", "label": "ML task", "help": "Prediction target and task type (regression, classification, optimisation, generation)", "required": True},
    {"name": "method", "label": "Method", "help": "Algorithm family and named models", "required": True},
    {"name": "data", "label": "Data", "help": "Source (experimental, simulated, literature-compiled), sample size, number of features", "required": True},
    {"name": "validation", "label": "Validation", "help": "Split scheme, cross-validation, external validation, whether the test set was held out", "required": True},
    {"name": "performance", "label": "Performance", "help": "Metrics and best reported values"},
    {"name": "leakage", "label": "Leakage risk", "type": "single", "options": ["low", "some", "high", "unclear"],
     "help": "Whether features can carry information about the target, or splits can mix related samples"},
    {"name": "availability", "label": "Data and code availability", "help": "What the paper's statements say"},
]

QUEUES = {
    "known-items": screening(
        "Known studies: works cited by the evaluation reviews",
        "Every work cited by an evaluation review, screened against the eligibility criteria. Included works form the known-study "
        "list of their stage, used to measure recall.", 2),
    "test-sample": screening(
        "Test sample: 1,000 records from the six searches",
        "A random sample stratified by search strategy. Scored against every model run; never shown to the prompt.", 3),
    "dev-sample": screening(
        "Development sample: 200 records",
        "The only records the prompt may be developed on. Disjoint from the test sample and the known studies.", 4),
    "extraction-reference": {
        "title": "Extraction reference: 50 included studies",
        "description": "Two people extract the same fields from each study, with the passage each value comes from. "
                       "Reconciled values are the reference for the models' extraction.",
        "kind": "extraction", "order_key": 5,
        "options": [{"value": "extracted", "label": "Extracted", "key": "x"},
                    {"value": "no_full_text", "label": "No full text", "key": "n"}],
        "extract_fields": EXTRACT_FIELDS, "stage_labels": dr.STAGE_LABELS,
        "reviewers_required": 2, "created": "2026-12-12", "revised": "2026-12-12: first version",
    },
}

if __name__ == "__main__":
    for qid, cfg in QUEUES.items():
        d = os.path.join(HERE, "..", qid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "queue.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        if not os.path.exists(os.path.join(d, "records.json")):
            with open(os.path.join(d, "records.json"), "w", encoding="utf-8") as f:
                json.dump([], f)
        print("wrote", qid)
