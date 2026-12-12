# Prompts and queries

Every text a model reads, and every database query, lives here and is versioned twice: by git, and by the app's
Prompt versions registry, which stores each version with its SHA-256 hash.

1. Edit a file here.
2. `python -m pipeline prompt push` adds a new version for each file whose text changed (files whose first line
   says TODO are skipped).
3. `python -m pipeline lock` freezes the versions used for the test runs. A frozen version cannot change; the
   lock writes their hashes to `hashes/` for a public commit.

| File | Used by |
|---|---|
| `screening.md` | title-and-abstract screening (drafted from the primary-study tree: `python -m pipeline prompt draft`) |
| `fulltext.md` | full-text screening and extraction |
| `synthesis.md` | the stage-by-stage synthesis of each run |
| `query_writer.md` | strategy 5: each model writes its own query |
| `queries/s1.txt` | strategy 1 Boolean query (OpenAlex parameters) |
| `queries/s2.txt` | strategy 2 keyword-topic query |
| `queries/s3.txt` | strategy 3: text the broad pool is ranked against |
| `queries/s6.txt` | strategy 6 broad filter |

AI raters of the candidate domain reviews read the screening manual the app renders from the domain-review tree
(versioned by the app), through the MCP connector or `python -m pipeline rate`.
