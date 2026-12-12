# PRISMA review app

A lean web app for the LLM-guided PRISMA review of ML/AI in sustainable hydrocarbon fuels research (RSER paper):
the work plan and its progress, the research protocol, blind screening by two researchers per record,
reconciliation, agreement statistics and CSV export, study records, outcomes, and a Run button for each pipeline
step once what it waits for is done.

```
Browser ──► CloudFront ──► S3 (web/: static HTML, JS, CSS)
   │
   └─ Bearer ID token ──► API Gateway (HTTP API, Cognito JWT authorizer) ──► Lambda (backend/) ──► S3 data bucket
Sign-in: Cognito hosted UI, invited users only (group: researchers; AI rater accounts: ai-raters)
Run button on a ready work item ──► Lambda (backend/auto.py) ──► CodeBuild: python -m pipeline <step>
```

## Blinding

The backend, not the browser, enforces it:

- every person is a researcher with the same rights; there are no admin or reviewer roles;
- a researcher screening receives only a record's title, abstract, year, venue, type and link, and their own decision;
- each record is screened by the first `reviewers_required` researchers (two) who decide it; after that it is no longer
  offered to anyone, and a further person's decision is refused;
- other people's decisions are shown (reconciliation, agreement, export) only for records that already have all their
  human decisions, so nobody sees them while they could still screen that record;
- AI raters are accounts in the `ai-raters` group that rate through the MCP endpoint, stored with ids
  starting `ai-`: their ratings stay hidden like any reviewer's, appear at reconciliation and in the
  agreement statistics, and never count towards `reviewers_required`, which counts humans only. An AI
  rater sees only the manual, one record at a time (no DOI or link) and its own progress;
- records are shown in a fixed random order, so the draft grouping cannot leak through order;
- once a researcher saves the reconciled decision, the record is closed to further decisions.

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
scripts/add_user.sh you@example.org          # a researcher; Cognito e-mails the app address and a temporary password
scripts/add_user.sh colleague@example.org
python scripts/load_queue.py <path>/review_app_data/queues/domain-reviews --config queues/domain-reviews/queue.json
python scripts/load_guide.py guides/domain-reviews/guide.json domain-reviews
python scripts/load_rater.py guides/domain-reviews/rater.json domain-reviews
```

`load_queue.py` refuses to replace a queue's records once a human reviewer has decided on it (AI raters'
decisions do not block it; reload them with `park_design_aid.py`). `--config` takes the queue
definition from another file, such as `queues/domain-reviews/queue.json` in this repository.

### Decision trees and in-scope lists

`queues/domain-reviews/build_queue.py` writes `queue.json`: the eligibility tree (v2: review, ML/AI central,
renewable carbon source, in-scope fuel / blend component / precursor, bio-alcohol and biogas production), the
stage tree, and the in-scope lists each question refers to (FS sources, F fuels, B blend components, P
precursors, R routes, X excluded production topics), with their regulatory and standards sources. The engine
(`backend/tree.py`) lets Unclear continue to the next question, so a later certain exclusion still decides.
The API checks a saved decision against its path; reviewers can still decide without the tree.

### AI raters (MCP)

`POST /mcp` is an MCP server (2026-07-28, with the legacy initialize handshake for older clients) that AI
raters use as a connector in claude.ai or ChatGPT. Tools: `get_guidelines`, `get_next_record`,
`submit_rating`, `get_progress`; resources: the manual, each list, the rating schema; prompt:
`screen_records`. The manual (`backend/manual.py`) is built from the queue's tree and lists plus
`guides/<queue>/rater.json`, and says nothing about the study, other raters or expected results.
`submit_rating` checks the answers against the tree, every quote against the title and abstract, and the
list codes; the server derives the decision. Each rater sees the records in its own random order and rates
each once.

Sign-in: the API is the OAuth authorization server the connector sees (`backend/oauth.py`: protected-resource
and authorization-server metadata, registration for claude.ai and ChatGPT callbacks, authorize, callback with
`iss`, token), with Cognito doing the sign-in behind it. Only accounts in the `ai-raters` group can use `/mcp`,
and they cannot use the reviewers' API. Create one account per model:

```bash
scripts/add_user.sh you+rater-claude@example.org ai-raters
python scripts/load_rater.py guides/domain-reviews/rater.json domain-reviews
```

Then add the `McpUrl` stack output as a custom connector, sign in with the rater account, and run the
`screen_records` prompt in a chat with memory and other tools off.

### The study layer: research progress, study records and outcomes

The homepage is the work plan as a timeline with no dates (`backend/plan_spec.py` is its single source, read by the
homepage, the slide deck and the pipeline): 34 work items in seven phases, each marked **Human**, **Script** or **AI**,
placed by what it waits for so that items in one column can run in parallel, the critical path outlined, and each
bar filled as far as the stored decisions, study records and pipeline job log say it has got. AI items carry a cost
estimate (`backend/costs.py`: list prices and token assumptions; it follows the pool size once recorded) and what has
been spent. Clicking a row shows how to do it (an app page or a pipeline command), what it waits for, its last run
and the paper sections it feeds. The page shows counts only, never anyone's decisions.

- **Queues of the reference set** (`queues/primary-studies/build_queues.py` writes their settings): `known-items`,
  `test-sample` and `dev-sample` use the same decision trees as the domain reviews, asked of primary studies;
  `extraction-reference` is an extraction queue (two people fill the same fields, each with the passage it comes from,
  then an admin reconciles them). Their records come from `scripts/build_reference_queues.py`
  (`known-items`, `samples`, `extraction`), which reads the split, the search runs and the finals from the store and
  fetches metadata from OpenAlex; load them with `scripts/load_queue.py`.
- **Study records** (`#/study`): search runs (with the retrieved work IDs), models, prompt versions (hashed; frozen ones
  cannot change), model runs (with their outputs), expert nominations, checked synthesis claims, decisions and deviations.
  Any researcher adds and edits them; the author stays recorded. Every change is written to `audit/study/`.
- **Split and lock**: the seed/evaluation split of the confirmed reviews is drawn once, with a recorded seed, after all
  candidates are reconciled. Locking the reference set hashes the reconciled labels of the five reference queues, the split
  and the nominations (SHA-256), keeps that snapshot in `study/locks-data/`, and refuses any further human decision in
  those queues.
- **Outcomes** (`#/outcomes`): sensitivity, specificity, precision, MCC and cost-weighted MCC of each run on the
  test sample; Fleiss' kappa, changed decisions and Jaccard overlap across repeats; recall against the known studies per
  stage, for each search and each run; the AI raters' agreement with the reconciled decisions on the domain reviews;
  field-level extraction accuracy; share of synthesis claims supported. Proportions carry Wilson 95% intervals.
- **Facts recorded on a work item**: the few things people decide are entered on the item itself (click its row): the
  cost cap, nominations closed, the final screening prompt version, the public commit of the hashes, review written,
  deposit DOI, submission date. The pool size comes from strategy 6; the researchers are listed from Cognito.
  `scripts/seed_study.py` writes the decisions taken so far and the link to the paper draft.
- **Protocol** (`#/protocol`): the research protocol as versioned Markdown. Every save is a new version with author, note
  and SHA-256, made from a named base version (a stale save is refused). After the reference lock, a change also needs a
  reason and an expected effect and is entered in Deviations from the protocol. Researchers can edit it from Claude or
  another chat app through the researchers' MCP endpoint, `<ApiUrl>/mcp/research` (tools: get_protocol,
  list_protocol_versions, get_protocol_version, update_protocol, get_progress); it accepts researcher accounts only,
  and AI rater accounts cannot reach it.
- **Running the pipeline from the work plan** (`backend/auto.py`): nothing starts by itself. When the homepage loads, the API
  works out which pipeline commands are ready to run: everything their work item waits for is done, their own result is
  missing, they are not running, and for an AI command the cost cap is recorded. A ready item is marked **▶ ready to run**
  and listed under Ready to run; a researcher presses **Run** and the command starts as a build of the `Pipeline` CodeBuild
  project (`python -m pipeline …` on a copy of this repository, keys from Secrets Manager, Bedrock through IAM). The item
  then shows it running, then done or failed with a link to its log. Hash files, exports and the deposit bundle are copied
  to `study/artifacts/<item>/` (Files, on the item). People's steps, the AI raters' ratings, prompt development, the
  public commits and the Zenodo upload are not offered as buttons.

### Design aid

Claude's own draft classification of the 254 candidates (`design_aid` in records.json, and
`queues/<q>/design_aid/claude/`) is a research-design aid, not a rating: it set the candidate list and the
draft coverage table. `scripts/park_design_aid.py` moves AI decisions out of the raters' area.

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
- **Reconcile**: disagreements first, with each rater's tree path; "Finalise full agreements" closes
  records where all human reviewers chose the same decision, primary stage and other stages.
- **Agreement**: Cohen's κ for every pair of raters, Claude included (approximate 95% CI), percent
  agreement with Wilson interval, Fleiss' κ for the human reviewers and for all raters, and κ per tree
  question and for the primary stage.
- **Export CSV**: every record with each rater's decision, stages and tree path (Claude included)
  and the final decision.

## The pipeline: every scripted and AI step

`pipeline/` holds one command per Script or AI item of the work plan, run from the repository root in AWS CloudShell
(or anywhere with AWS credentials for the stack). Standard library plus boto3; `pip install --user pypdf` lets the
full-text step extract text from PDFs. Every command writes itself to the job log (`study/jobs/`), which the homepage
reads, and paid model steps stop before passing the cost cap. In the app each one is a Run button on its work item
(above); run one by hand here only to repeat or test it.

```bash
python -m pipeline check                              # connectors: OpenAlex, Crossref, Semantic Scholar, every model
python -m pipeline prompt push                        # new versions of changed files in prompts/ (hashed in the app)
python -m pipeline rate --model <id>                  # a model rates the 254 candidate reviews (model test)
python -m pipeline known-items                        # works cited by the evaluation reviews → known-studies queue
python -m pipeline search --strategy s1               # s1, s2, s6 from prompts/queries; s4 citation chaining;
python -m pipeline search --strategy s5 --model <id>  #   s5 the model's own query; s3 embedding rank of the pool
python -m pipeline enrich                             # missing abstracts from Crossref, then Semantic Scholar
python -m pipeline samples                            # test (1,000) and development (200) samples → their queues
python -m pipeline screen --model <id> --sample dev-sample   # prompt development: sensitivity and the misses
python -m pipeline lock                               # lock labels, freeze prompts, write hashes/ → commit and push
python -m pipeline extraction-sample                  # 50 included studies for two extractors
python -m pipeline screen --model <id> --repeat 1     # the model runs (Anthropic batches: then `collect`)
python -m pipeline baselines                          # TF-IDF logistic regression and active-learning simulation
python -m pipeline fulltext                           # open full texts (OpenAlex, Semantic Scholar, arXiv), route of each
python -m pipeline extract --model <id> --repeat 1    # full-text screening and extraction
python -m pipeline synthesise-all                     # each run's synthesis
python -m pipeline verify                             # cited DOIs resolve? and the claim sample to check
python -m pipeline export                             # outcomes with bootstrap intervals, CSV tables
python -m pipeline deposit                            # pseudonymised bundle for Zenodo
```

**Connectors** (`pipeline/connectors/`): OpenAlex, Crossref, Semantic Scholar (paced to one request per second with a
key, one per 3.5 s in the shared anonymous pool, with Retry-After back-off on 429), arXiv (one request every three
seconds on a single connection, at most 2,000 results per call, as its terms of use and user manual require; used as
the last full-text route); models through the Anthropic API
(Message Batches at half price), Amazon Bedrock (Converse with your IAM credentials, no key; Cohere or Titan
embeddings) or any OpenAI-compatible endpoint, and a simulated connection for dry runs. A model's connection, endpoint,
prices and key name are fields of its record in Study records → Models. Keys come only from the environment or AWS
Secrets Manager (for example `prisma-review/anthropic`, `prisma-review/semantic-scholar`), never from files or chat.

**Versioned prompts** (`prompts/`): the screening, full-text, synthesis and query-writer prompts and the search queries
of strategies 1, 2, 3 and 6. `prompt push` stores a new version, with its SHA-256, only when a file changed; the lock
freezes the versions used for the test runs.

**Instead of registration**, the lock writes the SHA-256 of the reconciled reference labels and of the frozen prompts to
`hashes/`; committing that folder to this public repository before any test run dates them. Data and code are deposited
on Zenodo at submission.

`tests/test_pipeline.py` runs every command in order on a local store against simulated services.


Thank you to arXiv for use of its open access interoperability.
