# PRISMA review app

A lean web app for the human decisions in the LLM-guided PRISMA review of ML/AI in sustainable
hydrocarbon fuels research (RSER paper): blind screening by two or more reviewers,
reconciliation, agreement statistics and CSV export.

```
Browser ──► CloudFront ──► S3 (web/: static HTML, JS, CSS)
   │
   └─ Bearer ID token ──► API Gateway (HTTP API, Cognito JWT authorizer) ──► Lambda (backend/) ──► S3 data bucket
Sign-in: Cognito hosted UI, invited users only (groups: reviewers, admins)
```

## Blinding

The backend, not the browser, enforces it:

- a reviewer receives only a record's title, abstract, year, venue, type and link, and their own decision;
- other reviewers' decisions are returned only to admins, and only for records that have all required
  human decisions and that the admin (if also a reviewer) has already screened;
- AI raters (Claude) are reviewers with ids starting `ai-`: their decisions are loaded with
  `scripts/load_ai_decisions.py`, stay hidden like any reviewer's, appear at reconciliation and in the
  agreement statistics, and never count towards `reviewers_required`, which counts humans only;
- records are shown in a fixed random order, so the draft grouping cannot leak through order;
- once an admin saves a final decision the record is locked for reviewers.

## Data layout (data bucket, versioned and retained)

| Key | Content |
| --- | --- |
| `queues/<q>/queue.json` | title, decision options, fields (for example value-chain stages), reviewers required |
| `queues/<q>/records.json` | records in display order; each record's `draft` is the source of Claude's AI-rater decisions and is never sent to reviewers |
| `queues/<q>/decisions/<user>/<record>.json` | one object per reviewer decision |
| `queues/<q>/final/<record>.json` | reconciled decision, with the reviewers' decisions it was based on |
| `audit/<q>/<time>-<user>-<record>.json` | append-only event log |

Bucket versioning keeps every earlier version of every object.

## Deploy

Needs Python 3.11+, Node 18+, the AWS CLI with credentials for the target account, and
`npm i -g aws-cdk`.

```bash
cd infra
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cdk bootstrap        # once per account and region
cdk deploy           # prints AppUrl, DataBucket, UserPoolId, ApiUrl
```

The stack deploys to `us-east-1`, the region of the OpenAlex snapshot bucket (`s3://openalex`), so
later engine runs can read the snapshot without cross-region transfer; pass `-c region=<name>` to
override. Run `cdk bootstrap aws://<account>/us-east-1` if that region is not bootstrapped yet, and
set `AWS_REGION=us-east-1` (or `--region us-east-1`) for the AWS CLI commands in `scripts/`.
The Cognito domain prefix defaults to `prisma-review-<account id>`; pass
`-c cognito_prefix=<name>` to choose another.

Then invite people and load a queue:

```bash
scripts/add_user.sh you@example.org reviewers admins
scripts/add_user.sh second.screener@example.org reviewers
python scripts/load_queue.py <path>/review_app_data/queues/domain-reviews
python scripts/load_ai_decisions.py <path>/review_app_data/queues/domain-reviews   # Claude as third rater
```

`load_queue.py` refuses to replace a queue's records once a human reviewer has decided on it (AI raters'
decisions do not block it; reload them with `load_ai_decisions.py --force`). `--config` takes the queue
definition from another file, such as `queues/domain-reviews/queue.json` in this repository.

### Decision trees

A queue can carry a `tree` (see `queues/domain-reviews/queue.json` and `backend/tree.py`): inclusion
questions answered yes, no or unclear, then stage questions answered yes or no. The screening card walks
the reviewer through it; the API checks that the saved decision and primary stage are what the path gives,
and stores the path, so agreement can be measured question by question. A reviewer can still decide
without the tree for a record it does not fit. AI raters' drafts can carry a `path` too.

Each queue can have a screening guide, the cards behind the **?** icon (inclusion and exclusion rules,
value-chain stage definitions, keys). Guides live in `guides/<queue>/guide.json` and can be replaced
at any time; S3 versioning keeps earlier versions:

```bash
python scripts/load_guide.py guides/domain-reviews/guide.json domain-reviews
```

## Develop locally

```bash
python scripts/load_queue.py <path>/queues/domain-reviews --local data
python -m backend.dev_server --data data      # http://127.0.0.1:8000, pick a pretend user at top right
python -m pytest
```

## Using it

- **Guide**: the **?** icon in the header (or the `?` key) opens the queue's screening guide; the small **?**
  icons next to the decision buttons and the stage list open the matching card, and each stage button's
  tooltip shows its definition.
- **Screen**: `y` / `n` / `u` answer the current question of the decision tree (Yes, No, Unclear);
  Backspace undoes the last answer and **change** reopens the tree from any question. The tree sets the
  decision and primary stage; `1`–`7` then tag other stages covered. Enter saves and moves to your next
  undecided record; ← goes back; Ctrl+Enter saves from the note box. **Decide without the tree** switches
  to `i` / `e` / `u` and a primary-stage menu.
- **Reconcile** (admins): disagreements first, with each rater's tree path; "Finalise full agreements" closes
  records where all human reviewers chose the same decision, primary stage and other stages.
- **Agreement** (admins): Cohen's κ for every pair of raters, Claude included (approximate 95% CI), percent
  agreement with Wilson interval, Fleiss' κ for the human reviewers and for all raters, and κ per tree
  question and for the primary stage.
- **Export CSV** (admins): every record with each rater's decision, stages and tree path (Claude included)
  and the final decision.

## Next: engine runs on Spot

The LLM review arms run longer than Lambda's 15 minutes. Planned: an AWS Batch compute environment on
Fargate Spot (or EC2 Spot) running the Python engine as a container, reading inputs from and writing
results to the same data bucket under `runs/<run id>/`, with checkpointing so a Spot interruption resumes
rather than restarts. Its outputs then load into new queues here (for example the double-screened sample S).
