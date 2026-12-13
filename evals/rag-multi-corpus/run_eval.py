"""Evaluate Ruvie retrieval against the RAG-Multi-Corpus subset.

The script is an HTTP client of a running Ruvie backend: it signs in with test
accounts, asks each question through ``POST /chat`` and scores the ranked
``citations`` event against the expected source documents. See README.md in this
folder for configuration and usage.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx


HERE = Path(__file__).resolve().parent
DATASET_COMMIT = "39071af3f4dd25e59f5c59a6f9b6e8e99cd643b3"
K_VALUES = (1, 3, 5, 10)
KNOWN_TYPES = frozenset({
    "Descriptive", "Analytical", "Comparative", "Boolean", "Temporal", "Procedural", "Open-Ended",
})
OTHER_TYPE = "Other"
SESSION_COOKIE = "ruvie_session"
DOCUMENT_EXTENSIONS = (".md", ".pdf", ".docx", ".pptx", ".html", ".txt")
ISOLATION_ACCOUNT = "outsider"
DENIED_PROJECT_CODES = frozenset({"project_not_found", "project_access_required"})


class EvalError(Exception):
    """A configuration, sign-in or setup problem that stops the run."""


@dataclass(frozen=True)
class Query:
    """One evaluation question and the normalized titles of its expected documents."""

    query_id: str
    enterprise: str
    query_type: str
    text: str
    expected: tuple[str, ...]


@dataclass(frozen=True)
class AskResult:
    """What one chat request returned.

    ``ranked`` lists normalized document titles in retrieval order, without duplicates.
    ``error`` is Ruvie's error code, ``http_<status>``, ``timeout``, ``network_error``
    or ``stream_incomplete``; it is None for a completed answer.
    """

    ranked: tuple[str, ...]
    citation_count: int
    answer_chars: int
    error: str | None
    latency_seconds: float


def normalize_title(name: str) -> str:
    """Return the comparison key of a document title or file name.

    Removes surrounding whitespace and one known document extension, treats
    underscores as spaces, collapses runs of whitespace and folds case, so
    ``" Fine-Dining Menus.md"`` matches the title ``"Fine-Dining Menus"`` and
    ``"awards_and_recognition.md"`` matches ``"Awards And Recognition"``.
    Other dots and hyphens in a title are kept.
    """
    value = name.strip()
    lowered = value.lower()
    for extension in DOCUMENT_EXTENSIONS:
        if lowered.endswith(extension):
            value = value[: -len(extension)]
            break
    return " ".join(value.replace("_", " ").split()).casefold()


def report_type(query_type: str) -> str:
    """Return the query type used in reports; undocumented types become ``Other``."""
    value = query_type.strip()
    return value if value in KNOWN_TYPES else OTHER_TYPE


def load_config(path: Path) -> dict:
    """Read and validate the JSON run configuration.

    Args:
        path: Configuration file, normally the git-ignored ``eval.config.json``.

    Returns:
        The parsed configuration.

    Raises:
        EvalError: When the file is missing, is not JSON, or lacks a required
            setting, an account or a password.
    """
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise EvalError(f"config not found: {path} (copy eval.config.example.json)") from None
    except json.JSONDecodeError as error:
        raise EvalError(f"config is not valid JSON: {path}: {error}") from None
    for key in ("base_url", "origin", "enterprises", "accounts"):
        if key not in config:
            raise EvalError(f"config is missing '{key}'")
    accounts = config["accounts"]
    for name, account in accounts.items():
        if not account.get("email") or not account.get("password"):
            raise EvalError(f"account '{name}' needs an email and a password")
    for enterprise, target in config["enterprises"].items():
        if not target.get("project") or target.get("account") not in accounts:
            raise EvalError(f"enterprise '{enterprise}' needs a project and a known account")
    return config


def load_queries(path: Path) -> list[Query]:
    """Read queries.csv into ``Query`` objects.

    Args:
        path: The filtered CSV with ``query_id`` and the four source columns.

    Returns:
        Queries in file order; ``expected`` holds unique normalized file stems.

    Raises:
        EvalError: When a row has no parsable supporting fact.
    """
    queries = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                facts = json.loads(row["Supporting Facts"])
            except json.JSONDecodeError:
                raise EvalError(f"query {row['query_id']}: Supporting Facts is not JSON") from None
            expected = tuple(dict.fromkeys(normalize_title(fact["filename"]) for fact in facts))
            if not expected:
                raise EvalError(f"query {row['query_id']}: no supporting facts")
            queries.append(Query(row["query_id"], row["Enterprise Name"].strip(), row["Query Type"].strip(),
                                 row["Query"].strip(), expected))
    return queries


def select_queries(queries: Sequence[Query], *, sample: int | None = None, seed: int = 0,
                   ids: Sequence[str] | None = None, limit: int | None = None) -> list[Query]:
    """Choose the queries of one run, keeping file order.

    Args:
        queries: All queries.
        sample: Stratified sample size over (enterprise, report type), allocated in
            proportion to group size by largest remainder. None keeps every query.
        seed: Random seed of the sample; the same seed gives the same sample.
        ids: Only these query IDs, applied before ``sample``.
        limit: Keep at most this many queries, applied last.

    Returns:
        The selected queries in their original order.

    Raises:
        EvalError: When an ID is unknown or ``sample``/``limit`` is not positive.
    """
    selected = list(queries)
    if ids:
        known = {query.query_id for query in selected}
        unknown = [value for value in ids if value not in known]
        if unknown:
            raise EvalError(f"unknown query IDs: {', '.join(unknown)}")
        wanted = set(ids)
        selected = [query for query in selected if query.query_id in wanted]
    if sample is not None:
        if sample <= 0:
            raise EvalError("--sample must be positive")
        selected = _stratified_sample(selected, sample, seed)
    if limit is not None:
        if limit <= 0:
            raise EvalError("--limit must be positive")
        selected = selected[:limit]
    return selected


def _stratified_sample(queries: list[Query], size: int, seed: int) -> list[Query]:
    if size >= len(queries):
        return list(queries)
    groups: dict[tuple[str, str], list[Query]] = defaultdict(list)
    for query in queries:
        groups[(query.enterprise, report_type(query.query_type))].append(query)
    keys = sorted(groups)
    exact = {key: size * len(groups[key]) / len(queries) for key in keys}
    quotas = {key: int(exact[key]) for key in keys}
    remaining = size - sum(quotas.values())
    for key in sorted(keys, key=lambda item: (-(exact[item] - quotas[item]), item))[:remaining]:
        quotas[key] += 1
    rng = random.Random(seed)
    chosen: set[str] = set()
    for key in keys:
        members = list(groups[key])
        rng.shuffle(members)
        chosen.update(query.query_id for query in members[: quotas[key]])
    return [query for query in queries if query.query_id in chosen]


def parse_sse(lines: Iterable[str]) -> Iterator[tuple[str, dict]]:
    """Decode Server-Sent Events into ``(event, data)`` pairs.

    Multiple ``data:`` lines of one message are joined with newlines and parsed as
    JSON; a message without data yields an empty dict. Comment lines are skipped.
    A message still open when the input ends is yielded.

    Raises:
        ValueError: When a message's data is not JSON.
    """
    event, data = "message", []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            if data or event != "message":
                yield event, json.loads("\n".join(data)) if data else {}
            event, data = "message", []
        elif line.startswith(":"):
            continue
        else:
            name, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if name == "event":
                event = value
            elif name == "data":
                data.append(value)
    if data or event != "message":
        yield event, json.loads("\n".join(data)) if data else {}


def rank_documents(citations: Sequence[dict]) -> list[str]:
    """Collapse ranked chunk citations into ranked documents.

    Args:
        citations: The ``citations`` event list, in retrieval order.

    Returns:
        Normalized titles, each at the rank of its first chunk.
    """
    return list(dict.fromkeys(normalize_title(str(item.get("title", ""))) for item in citations))


def score(expected: Sequence[str], ranked: Sequence[str]) -> dict[str, float]:
    """Score one ranked document list against the expected documents.

    Args:
        expected: Normalized expected titles; must not be empty.
        ranked: Normalized retrieved titles in rank order.

    Returns:
        ``hit@k`` (1.0 when any expected document is in the top k), ``recall@k``
        (share of expected documents in the top k) for each k in ``K_VALUES``, and
        ``mrr`` (reciprocal rank of the first expected document, 0.0 if none).
    """
    wanted = set(expected)
    result: dict[str, float] = {}
    for k in K_VALUES:
        found = wanted.intersection(ranked[:k])
        result[f"hit@{k}"] = 1.0 if found else 0.0
        result[f"recall@{k}"] = len(found) / len(wanted)
    first = next((rank for rank, title in enumerate(ranked, 1) if title in wanted), None)
    result["mrr"] = 1.0 / first if first else 0.0
    return result


def summarize(records: Sequence[dict]) -> dict[str, dict[str, dict[str, float]]]:
    """Average scores overall, per enterprise and per report type.

    Records with an ``error`` count in ``n`` and ``errors`` but not in the metric
    means, so a provider outage does not read as a retrieval failure.

    Returns:
        ``{"overall": {"all": stats}, "by_enterprise": {...}, "by_type": {...}}`` where
        stats has ``n``, ``errors``, ``latency_seconds`` and every score key.
    """
    groupings = {"overall": lambda record: "all", "by_enterprise": lambda record: record["enterprise"],
                 "by_type": lambda record: record["report_type"]}
    summary = {}
    for name, key_of in groupings.items():
        buckets: dict[str, list[dict]] = defaultdict(list)
        for record in records:
            buckets[key_of(record)].append(record)
        summary[name] = {key: _stats(buckets[key]) for key in sorted(buckets)}
    return summary


def _stats(records: list[dict]) -> dict[str, float]:
    scored = [record for record in records if not record["error"]]
    stats: dict[str, float] = {"n": len(records), "errors": len(records) - len(scored)}
    keys = [f"{metric}@{k}" for metric in ("hit", "recall") for k in K_VALUES] + ["mrr"]
    for key in keys:
        stats[key] = sum(record["scores"][key] for record in scored) / len(scored) if scored else 0.0
    stats["latency_seconds"] = sum(record["latency_seconds"] for record in records) / len(records) if records else 0.0
    return stats


class RuvieClient:
    """A signed-in Ruvie API session for one account."""

    def __init__(self, base_url: str, origin: str, timeout: float) -> None:
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout,
                                    headers={"Origin": origin.rstrip("/")})
        self._cookie: str | None = None
        self._csrf: str | None = None

    def close(self) -> None:
        """Close the HTTP connection pool."""
        self._client.close()

    def login(self, email: str, password: str) -> None:
        """Sign in and keep the session cookie and CSRF token.

        The session cookie is marked ``Secure``, so it is sent back by hand: an
        HTTP client would not return it to an ``http://`` backend.

        Raises:
            EvalError: When sign-in fails; the password is never included.
        """
        response = self._client.post("/auth/login", json={"email": email, "password": password})
        if response.status_code != 200:
            detail = _error_code(response).replace(password, "***") if password else _error_code(response)
            raise EvalError(f"sign-in failed for {email}: HTTP {response.status_code} {detail}")
        self._cookie = response.cookies.get(SESSION_COOKIE)
        self._csrf = response.json().get("csrf_token")
        self._client.cookies.clear()
        if not self._cookie or not self._csrf:
            raise EvalError(f"sign-in for {email} returned no session")

    def _headers(self) -> dict[str, str]:
        return {"Cookie": f"{SESSION_COOKIE}={self._cookie}", "X-CSRF-Token": self._csrf or ""}

    def project_id(self, name: str) -> str:
        """Return the ID of an active project this account can open, by name.

        Raises:
            EvalError: When no active project has that name (case-insensitive).
        """
        response = self._client.get("/projects", headers=self._headers())
        if response.status_code != 200:
            raise EvalError(f"GET /projects failed: HTTP {response.status_code} {_error_code(response)}")
        items = response.json()["items"]
        wanted = name.strip().casefold()
        for item in items:
            if item["name"].strip().casefold() == wanted and not item["archived"]:
                return item["id"]
        available = ", ".join(sorted(item["name"] for item in items)) or "none"
        raise EvalError(f"project '{name}' not found for this account (available: {available})")

    def ask(self, message: str, project_id: str | None) -> AskResult:
        """Ask one question in a new conversation and collect the ranked sources.

        Args:
            message: The question.
            project_id: Project of the new conversation, or None for no project.

        Returns:
            The ranked documents and outcome; transport failures become an error code.
        """
        body: dict[str, str] = {"request_id": str(uuid.uuid4()), "message": message}
        if project_id:
            body["project_id"] = project_id
        started = time.monotonic()
        citations: list[dict] = []
        answer_chars, error, completed = 0, None, False
        try:
            with self._client.stream("POST", "/chat", json=body, headers=self._headers()) as response:
                if response.status_code != 200:
                    response.read()
                    error = _error_code(response) or f"http_{response.status_code}"
                else:
                    for event, data in parse_sse(response.iter_lines()):
                        if event == "delta":
                            answer_chars += len(str(data.get("text", "")))
                        elif event == "citations":
                            citations = list(data.get("citations", []))
                        elif event == "error":
                            error = str(data.get("code") or "error")
                        elif event == "completed":
                            completed = True
                            break
                    if not completed and error is None:
                        error = "stream_incomplete"
        except httpx.TimeoutException:
            error = "timeout"
        except httpx.TransportError:
            error = "network_error"
        return AskResult(tuple(rank_documents(citations)), len(citations), answer_chars, error,
                         round(time.monotonic() - started, 3))


def _error_code(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return ""
    if isinstance(detail, dict):
        return str(detail.get("code", ""))
    return str(detail) if isinstance(detail, str) else ""


def sign_in(config: dict, account_names: Iterable[str]) -> dict[str, RuvieClient]:
    """Sign in each named account once; close what opened if one fails."""
    clients: dict[str, RuvieClient] = {}
    try:
        for name in dict.fromkeys(account_names):
            account = config["accounts"][name]
            client = RuvieClient(config["base_url"], config["origin"], float(config.get("timeout_seconds", 180)))
            clients[name] = client
            client.login(account["email"], account["password"])
    except BaseException:
        for client in clients.values():
            client.close()
        raise
    return clients


def run_queries(config: dict, queries: Sequence[Query], run_dir: Path, *, delay: float) -> list[dict]:
    """Ask every query with its enterprise's account and project; append to results.jsonl.

    Queries already in ``results.jsonl`` are skipped, so a run can be resumed.

    Returns:
        All records of the run, earlier ones included.
    """
    results_path = run_dir / "results.jsonl"
    records = _read_records(results_path)
    done = {record["query_id"] for record in records}
    pending = [query for query in queries if query.query_id not in done]
    enterprises = config["enterprises"]
    missing = sorted({query.enterprise for query in pending} - set(enterprises))
    if missing:
        raise EvalError(f"no project configured for: {', '.join(missing)}")
    needed = {query.enterprise for query in pending}
    clients = sign_in(config, (enterprises[name]["account"] for name in sorted(needed)))
    try:
        projects = {name: clients[enterprises[name]["account"]].project_id(enterprises[name]["project"])
                    for name in sorted(needed)}
        with results_path.open("a", encoding="utf-8") as handle:
            for index, query in enumerate(pending, 1):
                client = clients[enterprises[query.enterprise]["account"]]
                result = client.ask(query.text, projects[query.enterprise])
                record = _record(query, result)
                records.append(record)
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                outcome = result.error or f"hit@5={record['scores']['hit@5']:.0f} mrr={record['scores']['mrr']:.2f}"
                print(f"[{index}/{len(pending)}] q{query.query_id} {outcome} ({result.latency_seconds:.1f}s)",
                      flush=True)
                if delay and index < len(pending):
                    time.sleep(delay)
    finally:
        for client in clients.values():
            client.close()
    return records


def _record(query: Query, result: AskResult) -> dict:
    return {
        "query_id": query.query_id,
        "enterprise": query.enterprise,
        "query_type": query.query_type,
        "report_type": report_type(query.query_type),
        "query": query.text,
        "expected": list(query.expected),
        "retrieved": list(result.ranked),
        "citation_count": result.citation_count,
        "answer_chars": result.answer_chars,
        "error": result.error,
        "latency_seconds": result.latency_seconds,
        "scores": None if result.error else score(query.expected, result.ranked),
    }


def _read_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_isolation_checks(config: dict, queries: Sequence[Query], *, size: int, seed: int) -> list[dict]:
    """Check that project documents do not leak to accounts that may not read them.

    1. The first enterprise's account asks questions of the second enterprise in its
       own project: none of the second enterprise's titles may be retrieved.
    2. That account asks with the second enterprise's project ID: Ruvie must refuse.
    3. The ``outsider`` account asks without a project: no dataset title may be retrieved.

    Args:
        config: Run configuration with exactly two enterprises and an ``outsider`` account.
        queries: All queries, used for questions and for the titles of each enterprise.
        size: Questions asked in checks 1 and 3.
        seed: Seed for choosing those questions.

    Returns:
        One dict per check with ``name``, ``passed``, ``detail`` and ``violations``.
        A check with only failed requests does not pass.

    Raises:
        EvalError: When the configuration does not allow the checks.
    """
    enterprises = sorted(config["enterprises"])
    if len(enterprises) != 2 or ISOLATION_ACCOUNT not in config["accounts"]:
        raise EvalError(f"isolation checks need two enterprises and an '{ISOLATION_ACCOUNT}' account")
    home, other = enterprises
    titles: dict[str, set[str]] = defaultdict(set)
    for query in queries:
        titles[query.enterprise].update(query.expected)
    home_account = config["enterprises"][home]["account"]
    other_account = config["enterprises"][other]["account"]
    clients = sign_in(config, [home_account, other_account, ISOLATION_ACCOUNT])
    try:
        home_project = clients[home_account].project_id(config["enterprises"][home]["project"])
        other_project = clients[other_account].project_id(config["enterprises"][other]["project"])
        other_queries = select_queries([q for q in queries if q.enterprise == other], sample=size, seed=seed)
        mixed_queries = select_queries(queries, sample=size, seed=seed)
        checks = [
            _leak_check(f"{home_account} asks {other} questions in project {home}",
                        clients[home_account], other_queries, home_project, titles[other]),
            _denied_check(f"{home_account} uses the project ID of {other}",
                          clients[home_account], other_queries[0], other_project),
            _leak_check(f"{ISOLATION_ACCOUNT} asks without a project", clients[ISOLATION_ACCOUNT],
                        mixed_queries, None, titles[home] | titles[other]),
        ]
    finally:
        for client in clients.values():
            client.close()
    return checks


def _leak_check(name: str, client: RuvieClient, queries: Sequence[Query], project_id: str | None,
                forbidden: set[str]) -> dict:
    violations, errors = [], []
    for query in queries:
        result = client.ask(query.text, project_id)
        if result.error:
            errors.append({"query_id": query.query_id, "error": result.error})
            continue
        leaked = sorted(forbidden.intersection(result.ranked))
        if leaked:
            violations.append({"query_id": query.query_id, "titles": leaked})
    answered = len(queries) - len(errors)
    passed = not violations and answered > 0
    detail = f"{answered}/{len(queries)} answered, {len(violations)} leaked"
    return {"name": name, "passed": passed, "detail": detail, "violations": violations, "errors": errors}


def _denied_check(name: str, client: RuvieClient, query: Query, project_id: str) -> dict:
    result = client.ask(query.text, project_id)
    passed = result.error in DENIED_PROJECT_CODES
    detail = f"error={result.error}, retrieved={len(result.ranked)} documents"
    violations = [] if passed else [{"query_id": query.query_id, "error": result.error,
                                     "titles": list(result.ranked)}]
    return {"name": name, "passed": passed, "detail": detail, "violations": violations, "errors": []}


def write_reports(run_dir: Path, records: Sequence[dict]) -> dict:
    """Write summary.json, summary.md and misses.csv; return the summary."""
    summary = summarize(records)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (run_dir / "summary.md").write_text(_summary_markdown(summary), encoding="utf-8")
    with (run_dir / "misses.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["query_id", "enterprise", "query_type", "query", "expected", "retrieved", "error"])
        for record in records:
            if record["error"] or not record["scores"]["hit@10"]:
                writer.writerow([record["query_id"], record["enterprise"], record["query_type"], record["query"],
                                 " | ".join(record["expected"]), " | ".join(record["retrieved"]),
                                 record["error"] or ""])
    return summary


def _summary_markdown(summary: dict) -> str:
    columns = ["n", "errors", "hit@1", "hit@3", "hit@5", "hit@10", "recall@5", "recall@10", "mrr",
               "latency_seconds"]
    lines = ["# Retrieval summary", ""]
    for section, title in (("overall", "Overall"), ("by_enterprise", "By enterprise"), ("by_type", "By query type")):
        lines += [f"## {title}", "", "| group | " + " | ".join(columns) + " |",
                  "|---" * (len(columns) + 1) + "|"]
        for group, stats in summary[section].items():
            cells = [str(int(stats[c])) if c in ("n", "errors") else f"{stats[c]:.3f}" for c in columns]
            lines.append(f"| {group} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def _git_state() -> dict[str, str | bool | None]:
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True,
                                check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=HERE, capture_output=True, text=True,
                                    check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return {"ruvie_commit": None, "ruvie_dirty": None}
    return {"ruvie_commit": commit, "ruvie_dirty": dirty}


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate Ruvie retrieval on RAG-Multi-Corpus.")
    parser.add_argument("--config", type=Path, default=HERE / "eval.config.json")
    parser.add_argument("--queries", type=Path, default=HERE / "queries.csv")
    parser.add_argument("--output-dir", type=Path, default=HERE / "runs")
    parser.add_argument("--label", default="run", help="short name of the run, e.g. md-only")
    parser.add_argument("--sample", type=int, help="stratified sample size")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--ids", help="comma-separated query IDs")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between questions")
    parser.add_argument("--resume", type=Path, help="existing run folder to continue")
    parser.add_argument("--isolation", action="store_true", help="run only the access-isolation checks")
    parser.add_argument("--isolation-size", type=int, default=10)
    return parser.parse_args(argv)


def _new_run_dir(output_dir: Path, label: str) -> Path:
    safe = "".join(char if char.isalnum() or char in "-_" else "-" for char in label) or "run"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_dir = output_dir / f"{stamp}_{safe}"
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def main(argv: Sequence[str] | None = None) -> int:
    """Run the evaluation; return 0 on success, 1 on a failed isolation check, 2 on setup errors."""
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
        queries = load_queries(args.queries)
        if args.resume:
            if not (args.resume / "run.json").exists():
                raise EvalError(f"not a run folder: {args.resume}")
            run_dir = args.resume
            meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        else:
            run_dir = _new_run_dir(args.output_dir, args.label)
            meta = {"label": args.label, "mode": "isolation" if args.isolation else "retrieval",
                    "started_at": datetime.now(timezone.utc).isoformat(), "dataset_commit": DATASET_COMMIT,
                    "base_url": config["base_url"], "notes": config.get("notes", ""),
                    "args": {key: str(value) if isinstance(value, Path) else value
                             for key, value in vars(args).items()},
                    **_git_state()}
        print(f"Run folder: {run_dir}", flush=True)
        if args.isolation:
            checks = run_isolation_checks(config, queries, size=args.isolation_size, seed=args.seed)
            (run_dir / "isolation.json").write_text(json.dumps(checks, indent=2, ensure_ascii=False),
                                                    encoding="utf-8")
            for check in checks:
                print(f"{'PASS' if check['passed'] else 'FAIL'}  {check['name']}: {check['detail']}")
            exit_code = 0 if all(check["passed"] for check in checks) else 1
        else:
            ids = [value.strip() for value in args.ids.split(",") if value.strip()] if args.ids else None
            selected = select_queries(queries, sample=args.sample, seed=args.seed, ids=ids, limit=args.limit)
            meta["query_ids"] = meta.get("query_ids") or [query.query_id for query in selected]
            (run_dir / "run.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            wanted = set(meta["query_ids"])
            records = run_queries(config, [q for q in queries if q.query_id in wanted], run_dir, delay=args.delay)
            overall = write_reports(run_dir, records)["overall"]["all"]
            print(f"Done: n={int(overall['n'])} errors={int(overall['errors'])} "
                  f"hit@5={overall['hit@5']:.3f} recall@10={overall['recall@10']:.3f} mrr={overall['mrr']:.3f}")
            exit_code = 0
        meta["finished_at"] = datetime.now(timezone.utc).isoformat()
        (run_dir / "run.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        return exit_code
    except EvalError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
