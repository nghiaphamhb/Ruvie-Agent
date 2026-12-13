# RAG-Multi-Corpus retrieval evaluation

`run_eval.py` asks the questions in [queries.csv](queries.csv) through a running
Ruvie backend and scores the documents Ruvie retrieves against the expected ones.
[SOURCE.md](SOURCE.md) describes the data and where it comes from.

## Prepare Ruvie

1. As an administrator, create the projects `Cendara University` and `CloudWay 24`.
2. Add one test account to each project. Add a third test account to no project.
3. Upload the documents of each enterprise to its project, from the source
   repository's `datasets/Cendara University/<format>/` and
   `datasets/CloudWay-24/<format>/` (see SOURCE.md). Set every title to the file
   name without its extension, for example `financial_aid`; case and underscores
   versus spaces do not matter (`Financial Aid` also matches). Upload each document
   once per project, in one format.
4. Wait until every document is Ready.

## Configure

Copy the example and fill in the accounts. `eval.config.json` is git-ignored;
keep passwords only there.

~~~powershell
Copy-Item evals\rag-multi-corpus\eval.config.example.json evals\rag-multi-corpus\eval.config.json
~~~

- `enterprises` maps each `Enterprise Name` of the CSV to the Ruvie project name and
  the account that asks its questions.
- `outsider` is the account in no project, used only by the isolation checks.
- `origin` must be listed in the backend's `AUTH_ALLOWED_ORIGINS`.
- `notes` is copied into `run.json`; record the LLM, embedding profile and uploaded
  formats there, because the API does not report them.

## Run

Run from the repository root with the backend, worker and PostgreSQL running.

A smoke test with two questions:

~~~powershell
.\.venv\Scripts\python.exe evals\rag-multi-corpus\run_eval.py --limit 2 --label smoke
~~~

A stratified sample of 100 questions (same seed, same questions):

~~~powershell
.\.venv\Scripts\python.exe evals\rag-multi-corpus\run_eval.py --sample 100 --label md-only
~~~

All 351 questions:

~~~powershell
.\.venv\Scripts\python.exe evals\rag-multi-corpus\run_eval.py --label md-only-full
~~~

Access-isolation checks:

~~~powershell
.\.venv\Scripts\python.exe evals\rag-multi-corpus\run_eval.py --isolation --label isolation
~~~

Continue an interrupted run:

~~~powershell
.\.venv\Scripts\python.exe evals\rag-multi-corpus\run_eval.py --resume evals\rag-multi-corpus\runs\<run folder>
~~~

Other options: `--ids 327,330`, `--seed`, `--delay <seconds>`, `--isolation-size`.
Questions run one at a time. Each one starts a new conversation in the account's
history and makes one LLM call, because Ruvie sends sources only after the answer.

## Results

Each run writes `evals/rag-multi-corpus/runs/<UTC time>_<label>/` (git-ignored):

| File | Content |
|---|---|
| `run.json` | Ruvie commit and dirty flag, dataset commit, options, notes, query IDs, times |
| `results.jsonl` | One line per question: expected and retrieved documents, scores, error, latency |
| `summary.md`, `summary.json` | Scores overall, per enterprise and per query type |
| `misses.csv` | Questions whose expected documents are not among the retrieved ones, or that failed |
| `isolation.json` | Isolation checks with their violations (isolation mode only) |

Scores come from the `citations` event, which lists every retrieved chunk in rank
order (up to 10). Chunks are collapsed into documents at the rank of their first
chunk, then compared with the expected file names:

- `hit@k`: at least one expected document is in the top k.
- `recall@k`: share of the expected documents in the top k.
- `mrr`: 1 / rank of the first expected document, 0 if none.

Failed requests count in `n` and `errors` but not in the score means. Query types
outside the seven documented ones are reported as `Other`.

Isolation checks, all of which must pass (exit code 1 otherwise):

1. The Cendara account asks CloudWay questions in its project: no CloudWay document
   may be retrieved.
2. The Cendara account uses the CloudWay project ID: Ruvie must refuse.
3. The outsider account asks without a project: no dataset document may be retrieved.

Exit codes: 0 success, 1 failed isolation check, 2 configuration or sign-in error.

## Tests

~~~powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s evals/rag-multi-corpus/tests -t evals/rag-multi-corpus -p 'test_*.py'
~~~
