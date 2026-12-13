"""Exercise the evaluation runner without external services."""

import copy
import csv
import io
import json
import tempfile
import unittest
import uuid
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

import run_eval


CLIENT_CLASS = run_eval.RuvieClient
BASE_URL = "http://backend.test"
ORIGIN = "http://frontend.test"
PASSWORD = "test-password-never-display"
METRIC_KEYS = tuple(
    f"{metric}@{k}" for metric in ("hit", "recall") for k in (1, 3, 5, 10)
) + ("mrr",)


def config_fixture():
    """Return independent credentials and project mappings for two enterprises."""
    return {
        "base_url": BASE_URL,
        "origin": ORIGIN,
        "accounts": {
            name: {"email": f"{name}@example.test", "password": PASSWORD}
            for name in ("alice", "bob", "outsider")
        },
        "enterprises": {
            "Alpha": {"account": "alice", "project": "Alpha Project"},
            "Beta": {"account": "bob", "project": "Beta Project"},
        },
    }


def query_fixture(query_id="q1", enterprise="Alpha", query_type="Descriptive",
                  expected=("alpha guide",)):
    """Build a query with a distinct question for request assertions."""
    return run_eval.Query(query_id, enterprise, query_type, f"Question {query_id}?", expected)


def record_fixture(query_id="q1", enterprise="Alpha", query_type="Descriptive",
                   ranked=("alpha guide",), error=None, latency=1.0):
    """Build a report record with independently specified outcome and latency."""
    return {
        "query_id": query_id,
        "enterprise": enterprise,
        "query_type": query_type,
        "report_type": query_type if query_type in run_eval.KNOWN_TYPES else "Other",
        "query": f"Question {query_id}?",
        "expected": ["alpha guide"],
        "retrieved": list(ranked),
        "citation_count": len(ranked),
        "answer_chars": 0,
        "error": error,
        "latency_seconds": latency,
        "scores": None if error else {
            **{f"hit@{k}": float("alpha guide" in ranked[:k]) for k in (1, 3, 5, 10)},
            **{f"recall@{k}": float("alpha guide" in ranked[:k]) for k in (1, 3, 5, 10)},
            "mrr": 1 / (ranked.index("alpha guide") + 1) if "alpha guide" in ranked else 0.0,
        },
    }


def sse_response(events):
    """Create a streaming response consumed through the real SSE parser."""
    body = "".join(f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in events)
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                          stream=httpx.ByteStream(body.encode("utf-8")))


class EvalTestCase(unittest.TestCase):
    """Supply temporary storage and an HTTP transport that cannot reach the network."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(patch.stopall)
        patch("httpx.HTTPTransport.handle_request",
              side_effect=AssertionError("Unexpected real HTTP request")).start()

    def write_json(self, filename, value):
        path = self.root / filename
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def mock_client(self, handler, base_url=BASE_URL, origin=ORIGIN, timeout=1):
        client = CLIENT_CLASS(base_url, origin, timeout)
        client._client.close()
        client._client = httpx.Client(base_url=base_url,
                                      transport=httpx.MockTransport(handler),
                                      headers={"Origin": origin}, trust_env=False)
        self.addCleanup(client.close)
        return client

    def backend(self, chat_handler=None):
        requests = []
        clients = []

        def handler(request):
            requests.append(request)
            if request.url.path == "/auth/login":
                body = json.loads(request.content)
                account = body["email"].split("@")[0]
                self.assertEqual(body["password"], PASSWORD)
                self.assertEqual(request.headers["Origin"], ORIGIN)
                return httpx.Response(200, json={"csrf_token": f"csrf-{account}"},
                                      headers={"Set-Cookie":
                                               f"ruvie_session={account}; Path=/; Secure; HttpOnly"})
            account = request.headers["Cookie"].removeprefix("ruvie_session=")
            self.assertEqual(request.headers["X-CSRF-Token"], f"csrf-{account}")
            if request.url.path == "/projects":
                items = {
                    "alice": [{"id": "alpha-project", "name": "Alpha Project", "archived": False}],
                    "bob": [{"id": "beta-project", "name": "Beta Project", "archived": False}],
                    "outsider": [],
                }
                return httpx.Response(200, json={"items": items[account]})
            self.assertEqual(request.url.path, "/chat")
            body = json.loads(request.content)
            if chat_handler:
                return chat_handler(account, body)
            return sse_response([("citations", {"citations": [{"title": "Alpha Guide.md"}]}),
                                 ("completed", {})])

        def factory(base_url, origin, timeout):
            client = self.mock_client(handler, base_url, origin, timeout)
            clients.append(client)
            return client

        patch.object(run_eval, "RuvieClient", side_effect=factory).start()
        return requests, clients


class TitleAndTypeTests(unittest.TestCase):
    def test_normalize_title_strips_whitespace_extension_and_case(self):
        self.assertEqual(run_eval.normalize_title(" Fine-Dining Menus.md"), "fine-dining menus")
        self.assertEqual(run_eval.normalize_title("  STRAßE.PDF \t"), "strasse")

    def test_normalize_title_keeps_other_dots_and_removes_only_one_extension(self):
        self.assertEqual(run_eval.normalize_title("v1.2 Guide"), "v1.2 guide")
        self.assertEqual(run_eval.normalize_title("Guide.md.pdf"), "guide.md")
        self.assertEqual(run_eval.normalize_title("guide.csv"), "guide.csv")

    def test_normalize_title_supports_all_document_extensions(self):
        for extension in (".md", ".pdf", ".docx", ".pptx", ".html", ".txt"):
            with self.subTest(extension=extension):
                self.assertEqual(run_eval.normalize_title(f" Guide{extension.upper()} "), "guide")

    def test_normalize_title_matches_underscore_filename_to_spaced_title(self):
        self.assertEqual(run_eval.normalize_title("awards_and_recognition.md"),
                         run_eval.normalize_title("Awards And Recognition"))

    def test_normalize_title_collapses_mixed_duplicate_separators(self):
        self.assertEqual(run_eval.normalize_title("a__b  c\td.pdf"), "a b c d")

    def test_normalize_title_keeps_hyphens_when_replacing_underscores(self):
        self.assertEqual(run_eval.normalize_title("Fine-Dining_Menus.docx"), "fine-dining menus")

    def test_report_type_preserves_seven_documented_types(self):
        types = {"Descriptive", "Analytical", "Comparative", "Boolean", "Temporal",
                 "Procedural", "Open-Ended"}
        self.assertEqual(run_eval.KNOWN_TYPES, types)
        for value in types:
            with self.subTest(value=value):
                self.assertEqual(run_eval.report_type(f" {value} "), value)

    def test_report_type_maps_undocumented_types_to_other(self):
        for value in ("Safety", "Eligibility Inquiry", "", "descriptive"):
            with self.subTest(value=value):
                self.assertEqual(run_eval.report_type(value), "Other")


class QueryLoadingTests(EvalTestCase):
    def write_queries(self, facts):
        path = self.root / "queries.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["query_id", "Enterprise Name", "Query Type", "Query", "Supporting Facts"])
            writer.writerow(["q1", " Alpha ", " Descriptive ", " Question? ", facts])
        return path

    def test_real_dataset_has_351_unique_queries_and_normalized_facts(self):
        path = run_eval.HERE / "queries.csv"
        queries = run_eval.load_queries(path)
        self.assertEqual(len(queries), 351)
        self.assertEqual(len({query.query_id for query in queries}), 351)
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([query.query_id for query in queries], [row["query_id"] for row in rows])
        for query, row in zip(queries, rows):
            with self.subTest(query_id=query.query_id):
                self.assertIsInstance(query.expected, tuple)
                self.assertTrue(query.expected)
                self.assertTrue(all(query.expected))
                self.assertEqual(len(query.expected), len(set(query.expected)))
                facts = json.loads(row["Supporting Facts"])
                expected = tuple(dict.fromkeys(run_eval.normalize_title(fact["filename"])
                                               for fact in facts))
                self.assertEqual(query.expected, expected)

    def test_load_queries_deduplicates_titles_and_strips_fields(self):
        path = self.write_queries(json.dumps([{"filename": " Guide.MD "}, {"filename": "guide.pdf"},
                                              {"filename": "Other.txt"}]))
        self.assertEqual(run_eval.load_queries(path), [
            run_eval.Query("q1", "Alpha", "Descriptive", "Question?", ("guide", "other"))])

    def test_load_queries_and_rank_documents_match_underscore_filename_to_spaced_title(self):
        path = self.write_queries(json.dumps([{"filename": "academic_calendar.md"}]))
        query, = run_eval.load_queries(path)
        ranked = run_eval.rank_documents([{"title": "Academic Calendar"}])
        self.assertEqual(query.expected, ("academic calendar",))
        self.assertEqual(ranked, ["academic calendar"])
        self.assertEqual(run_eval.score(query.expected, ranked)["hit@1"], 1.0)

    def test_load_queries_rejects_invalid_json(self):
        with self.assertRaisesRegex(run_eval.EvalError, "q1.*not JSON"):
            run_eval.load_queries(self.write_queries("[invalid"))

    def test_load_queries_rejects_empty_fact_list(self):
        with self.assertRaisesRegex(run_eval.EvalError, "q1.*no supporting facts"):
            run_eval.load_queries(self.write_queries("[]"))


class QuerySelectionTests(unittest.TestCase):
    def setUp(self):
        self.queries = []
        for enterprise, query_type, size in (("Alpha", "Descriptive", 17),
                                              ("Alpha", "Analytical", 11),
                                              ("Beta", "Boolean", 7),
                                              ("Beta", "Safety", 3),
                                              ("Beta", "Eligibility Inquiry", 2)):
            for _ in range(size):
                self.queries.append(query_fixture(str(len(self.queries)), enterprise, query_type))

    def test_ids_filter_keeps_original_order_and_deduplicates(self):
        self.assertEqual(run_eval.select_queries(self.queries, ids=["9", "2", "9"]),
                         [self.queries[2], self.queries[9]])

    def test_unknown_id_raises(self):
        with self.assertRaisesRegex(run_eval.EvalError, "unknown query IDs: missing"):
            run_eval.select_queries(self.queries, ids=["2", "missing"])

    def test_sample_is_deterministic_exact_and_seed_sensitive(self):
        original = list(self.queries)
        first = run_eval.select_queries(self.queries, sample=13, seed=7)
        self.assertEqual(first, run_eval.select_queries(self.queries, sample=13, seed=7))
        self.assertNotEqual(first, run_eval.select_queries(self.queries, sample=13, seed=8))
        self.assertEqual(len(first), 13)
        self.assertEqual(len({query.query_id for query in first}), 13)
        self.assertEqual(first, [query for query in self.queries if query in first])
        self.assertEqual(self.queries, original)

    def test_sample_uses_largest_remainder_by_enterprise_and_report_type(self):
        selected = run_eval.select_queries(self.queries, sample=13, seed=5)
        counts = Counter((query.enterprise, run_eval.report_type(query.query_type)) for query in selected)
        self.assertEqual(counts, {("Alpha", "Descriptive"): 5, ("Alpha", "Analytical"): 4,
                                  ("Beta", "Boolean"): 2, ("Beta", "Other"): 2})

    def test_largest_remainder_ties_use_sorted_group_order(self):
        queries = [query_fixture(str(i), enterprise) for i, enterprise in enumerate(("C", "B", "A"))]
        selected = run_eval.select_queries(queries, sample=2)
        self.assertEqual([query.enterprise for query in selected], ["B", "A"])

    def test_sample_at_least_population_returns_all(self):
        for size in (len(self.queries), len(self.queries) + 10):
            with self.subTest(size=size):
                self.assertEqual(run_eval.select_queries(self.queries, sample=size), self.queries)

    def test_ids_applied_before_sample_and_limit_applied_last(self):
        ids = [str(i) for i in range(5, 35)]
        filtered = self.queries[5:35]
        sampled = run_eval.select_queries(filtered, sample=12, seed=19)
        selected = run_eval.select_queries(self.queries, ids=ids, sample=12, seed=19, limit=4)
        self.assertEqual(selected, sampled[:4])
        self.assertEqual(run_eval.select_queries(self.queries, limit=3), self.queries[:3])

    def test_nonpositive_sample_and_limit_raise(self):
        for key in ("sample", "limit"):
            for value in (0, -1):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(run_eval.EvalError):
                        run_eval.select_queries(self.queries, **{key: value})


class SSETests(unittest.TestCase):
    def test_multiple_events_multiline_data_comments_and_crlf(self):
        lines = [": heartbeat\r\n", "event: accepted\r\n", 'data: {"id": 1}\r\n', "\r\n",
                 "event: delta\r\n", 'data: {"text":\r\n', ": ignored\r\n",
                 'data: "hello"}\r\n', "\r\n", 'data: {"default": true}\r\n', "\r\n"]
        self.assertEqual(list(run_eval.parse_sse(lines)), [
            ("accepted", {"id": 1}), ("delta", {"text": "hello"}), ("message", {"default": True})])

    def test_multiline_data_is_joined_with_newline(self):
        decoder = json.loads
        with patch.object(run_eval.json, "loads", wraps=decoder) as loads:
            self.assertEqual(list(run_eval.parse_sse(['data: {"a":', 'data: 1}', ""])),
                             [("message", {"a": 1})])
        loads.assert_called_once_with('{"a":\n1}')

    def test_final_message_without_trailing_blank_line(self):
        self.assertEqual(list(run_eval.parse_sse(["event: completed", 'data: {"ok": true}'])),
                         [("completed", {"ok": True})])

    def test_event_without_data_yields_empty_dict(self):
        self.assertEqual(list(run_eval.parse_sse(["event: accepted", ""])), [("accepted", {})])

    def test_final_event_without_data_yields_empty_dict(self):
        self.assertEqual(list(run_eval.parse_sse(["event: completed"])), [("completed", {})])

    def test_invalid_json_raises_value_error(self):
        for lines in (["data: invalid", ""], ["data: invalid"]):
            with self.subTest(lines=lines):
                with self.assertRaises(ValueError):
                    list(run_eval.parse_sse(lines))

    def test_comment_only_and_empty_input_produce_no_events(self):
        self.assertEqual(list(run_eval.parse_sse([": keepalive", "", "\r\n"])), [])
        self.assertEqual(list(run_eval.parse_sse([])), [])


class RankingAndScoringTests(unittest.TestCase):
    def test_rank_documents_collapses_chunks_in_first_seen_order(self):
        citations = [{"title": " B.MD "}, {"title": "A.pdf"}, {"title": "b.txt"},
                     {"title": "C.docx"}, {"title": "a"}]
        self.assertEqual(run_eval.rank_documents(citations), ["b", "a", "c"])

    def test_rank_documents_tolerates_missing_title(self):
        self.assertEqual(run_eval.rank_documents([{}, {"title": "Guide.md"}, {}]), ["", "guide"])
        self.assertEqual(run_eval.rank_documents([]), [])

    def test_score_hit_recall_cutoffs_and_mrr(self):
        ranked = ["noise1", "a", "noise2", "b", "noise3", "noise4", "noise5", "noise6", "noise7", "c"]
        scores = run_eval.score(["a", "b", "c", "missing"], ranked)
        self.assertEqual(scores, {"hit@1": 0.0, "recall@1": 0.0,
                                  "hit@3": 1.0, "recall@3": 0.25,
                                  "hit@5": 1.0, "recall@5": 0.5,
                                  "hit@10": 1.0, "recall@10": 0.75, "mrr": 0.5})

    def test_score_no_match_and_empty_ranked_give_zeros(self):
        for ranked in ([], ["other"]):
            with self.subTest(ranked=ranked):
                self.assertEqual(run_eval.score(["a"], ranked), dict.fromkeys(METRIC_KEYS, 0.0))

    def test_score_does_not_double_count_duplicate_expected_or_retrieved(self):
        scores = run_eval.score(["a", "a", "b"], ["a", "a", "other"])
        self.assertEqual(scores["mrr"], 1.0)
        for k in (1, 3, 5, 10):
            self.assertEqual(scores[f"hit@{k}"], 1.0)
            self.assertEqual(scores[f"recall@{k}"], 0.5)


class SummaryTests(unittest.TestCase):
    def test_summarize_groups_excludes_errors_from_means_and_includes_all_latencies(self):
        records = [record_fixture("a", latency=2), record_fixture("b", ranked=(), latency=4),
                   record_fixture("c", error="timeout", latency=12),
                   record_fixture("d", enterprise="Beta", query_type="Other", error="network_error", latency=6)]
        summary = run_eval.summarize(records)
        self.assertEqual(set(summary), {"overall", "by_enterprise", "by_type"})
        self.assertEqual(set(summary["by_enterprise"]), {"Alpha", "Beta"})
        self.assertEqual(set(summary["by_type"]), {"Descriptive", "Other"})
        overall = summary["overall"]["all"]
        self.assertEqual((overall["n"], overall["errors"], overall["latency_seconds"]), (4, 2, 6))
        for key in METRIC_KEYS:
            self.assertEqual(overall[key], 0.5)
        alpha = summary["by_enterprise"]["Alpha"]
        self.assertEqual((alpha["n"], alpha["errors"], alpha["latency_seconds"]), (3, 1, 6))
        self.assertEqual(summary["by_type"]["Descriptive"], alpha)
        for group in (summary["by_enterprise"]["Beta"], summary["by_type"]["Other"]):
            self.assertEqual((group["n"], group["errors"], group["latency_seconds"]), (1, 1, 6))
            for key in METRIC_KEYS:
                self.assertEqual(group[key], 0.0)

    def test_summarize_empty_records(self):
        self.assertEqual(run_eval.summarize([]), {"overall": {}, "by_enterprise": {}, "by_type": {}})


class ConfigTests(EvalTestCase):
    def assert_config_error(self, path):
        with self.assertRaises(run_eval.EvalError) as caught:
            run_eval.load_config(path)
        self.assertNotIn(PASSWORD, str(caught.exception))
        return str(caught.exception)

    def test_missing_file_raises(self):
        self.assertIn("config not found", self.assert_config_error(self.root / "missing.json"))

    def test_invalid_json_raises_without_exposing_password(self):
        path = self.root / "invalid.json"
        path.write_text('{"password": "' + PASSWORD + '",}', encoding="utf-8")
        self.assertIn("not valid JSON", self.assert_config_error(path))

    def test_each_missing_top_level_key_raises(self):
        for key in ("base_url", "origin", "accounts", "enterprises"):
            with self.subTest(key=key):
                config = config_fixture()
                del config[key]
                self.assertIn(key, self.assert_config_error(self.write_json("config.json", config)))

    def test_account_without_password_raises(self):
        config = config_fixture()
        del config["accounts"]["alice"]["password"]
        self.assertIn("password", self.assert_config_error(self.write_json("config.json", config)))

    def test_unknown_enterprise_account_raises(self):
        config = config_fixture()
        config["enterprises"]["Alpha"]["account"] = "unknown"
        self.assertIn("known account", self.assert_config_error(self.write_json("config.json", config)))

    def test_valid_config_is_returned(self):
        config = config_fixture()
        self.assertEqual(run_eval.load_config(self.write_json("config.json", config)), config)


class ClientTests(EvalTestCase):
    def test_login_sends_origin_json_and_reuses_secure_cookie_and_csrf_over_http(self):
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path == "/auth/login":
                return httpx.Response(200, json={"csrf_token": "csrf-value"},
                                      headers={"Set-Cookie": "ruvie_session=session-value; Path=/; Secure; HttpOnly"})
            if request.url.path == "/projects":
                return httpx.Response(200, json={"items": [
                    {"id": "project-1", "name": "Alpha Project", "archived": False}]})
            return sse_response([("completed", {})])

        client = self.mock_client(handler)
        client.login("alice@example.test", PASSWORD)
        self.assertEqual(json.loads(requests[0].content), {"email": "alice@example.test", "password": PASSWORD})
        self.assertEqual(requests[0].headers["Origin"], ORIGIN)
        self.assertEqual(requests[0].headers["Content-Type"], "application/json")
        self.assertEqual(client._cookie, "session-value")
        self.assertEqual(client._csrf, "csrf-value")
        self.assertEqual(len(client._client.cookies), 0)
        self.assertEqual(client.project_id("Alpha Project"), "project-1")
        self.assertIsNone(client.ask("Question?", "project-1").error)
        for request in requests[1:]:
            self.assertEqual(request.url.scheme, "http")
            self.assertEqual(request.headers["Cookie"], "ruvie_session=session-value")
            self.assertEqual(request.headers["X-CSRF-Token"], "csrf-value")
            self.assertEqual(request.headers["Origin"], ORIGIN)

    def test_failed_login_raises_without_password(self):
        client = self.mock_client(lambda request: httpx.Response(
            401, json={"detail": {"code": "invalid_credentials"}}))
        with self.assertRaises(run_eval.EvalError) as caught:
            client.login("alice@example.test", PASSWORD)
        self.assertIn("invalid_credentials", str(caught.exception))
        self.assertNotIn(PASSWORD, str(caught.exception))

    def test_failed_login_does_not_expose_password_echoed_by_server(self):
        client = self.mock_client(lambda request: httpx.Response(
            401, json={"detail": f"Invalid password: {PASSWORD}"}))
        with self.assertRaises(run_eval.EvalError) as caught:
            client.login("alice@example.test", PASSWORD)
        self.assertNotIn(PASSWORD, str(caught.exception))

    def test_login_requires_both_cookie_and_csrf(self):
        for cookie, csrf in ((True, False), (False, True)):
            with self.subTest(cookie=cookie, csrf=csrf):
                client = self.mock_client(lambda request: httpx.Response(
                    200, json={"csrf_token": "token"} if csrf else {},
                    headers={"Set-Cookie": "ruvie_session=session; Secure"} if cookie else {}))
                with self.assertRaisesRegex(run_eval.EvalError, "returned no session"):
                    client.login("alice@example.test", PASSWORD)

    def test_project_id_casefolds_names_and_skips_archived(self):
        items = [{"id": "archived", "name": "Straße", "archived": True},
                 {"id": "active", "name": " Straße ", "archived": False}]
        client = self.mock_client(lambda request: httpx.Response(200, json={"items": items}))
        self.assertEqual(client.project_id(" STRASSE "), "active")

    def test_project_id_missing_or_archived_raises_with_available_names(self):
        items = [{"id": "old", "name": "Retired", "archived": True},
                 {"id": "active", "name": "Available", "archived": False}]
        client = self.mock_client(lambda request: httpx.Response(200, json={"items": items}))
        for name in ("Missing", "Retired"):
            with self.subTest(name=name):
                with self.assertRaises(run_eval.EvalError) as caught:
                    client.project_id(name)
                self.assertIn("Available", str(caught.exception))
                self.assertIn("Retired", str(caught.exception))

    def test_ask_reads_stream_and_sends_optional_project_and_uuid(self):
        requests = []

        def handler(request):
            requests.append(request)
            return sse_response([("accepted", {"conversation_id": "conversation"}),
                                 ("delta", {"text": "Hello "}), ("delta", {"text": "world"}),
                                 ("citations", {"citations": [{"title": " B.MD "}, {"title": "A.pdf"},
                                                                {"title": "b.txt"}]}),
                                 ("completed", {})])

        client = self.mock_client(handler)
        with patch.object(run_eval.time, "monotonic", side_effect=[10.0, 10.125, 20.0, 20.5]):
            result = client.ask("First?", "project-1")
            second = client.ask("Second?", None)
        self.assertEqual(result, run_eval.AskResult(("b", "a"), 3, 11, None, 0.125))
        self.assertEqual(second.latency_seconds, 0.5)
        bodies = [json.loads(request.content) for request in requests]
        self.assertEqual(set(bodies[0]), {"message", "request_id", "project_id"})
        self.assertEqual(bodies[0]["project_id"], "project-1")
        self.assertEqual(bodies[0]["message"], "First?")
        self.assertEqual(set(bodies[1]), {"message", "request_id"})
        for body in bodies:
            self.assertEqual(str(uuid.UUID(body["request_id"])), body["request_id"])
        self.assertNotEqual(bodies[0]["request_id"], bodies[1]["request_id"])

    def test_ask_maps_error_event_to_code(self):
        client = self.mock_client(lambda request: sse_response([
            ("accepted", {}), ("error", {"code": "provider_unavailable"})]))
        self.assertEqual(client.ask("Question?", None).error, "provider_unavailable")

    def test_ask_maps_non_200_detail_code(self):
        client = self.mock_client(lambda request: httpx.Response(
            404, json={"detail": {"code": "project_not_found"}}))
        self.assertEqual(client.ask("Question?", "foreign-project").error, "project_not_found")

    def test_ask_falls_back_to_http_status(self):
        client = self.mock_client(lambda request: httpx.Response(503, text="Service unavailable"))
        self.assertEqual(client.ask("Question?", None).error, "http_503")

    def test_ask_maps_unfinished_stream(self):
        client = self.mock_client(lambda request: sse_response([
            ("accepted", {}), ("delta", {"text": "partial"})]))
        result = client.ask("Question?", None)
        self.assertEqual(result.error, "stream_incomplete")
        self.assertEqual(result.answer_chars, 7)

    def test_ask_maps_timeout(self):
        def handler(request):
            raise httpx.ReadTimeout("timed out", request=request)

        client = self.mock_client(handler)
        self.assertEqual(client.ask("Question?", None).error, "timeout")

    def test_ask_maps_transport_error(self):
        def handler(request):
            raise httpx.ConnectError("connection failed", request=request)

        client = self.mock_client(handler)
        self.assertEqual(client.ask("Question?", None).error, "network_error")


class RunQueriesTests(EvalTestCase):
    def test_run_queries_writes_jsonl_and_resumes_without_repeating_queries(self):
        requests, clients = self.backend()
        queries = [query_fixture("q1"), query_fixture("q2")]
        with redirect_stdout(io.StringIO()):
            first = run_eval.run_queries(config_fixture(), queries[:1], self.root, delay=0)
        results_path = self.root / "results.jsonl"
        first_bytes = results_path.read_bytes()
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["scores"]["hit@10"], 1.0)
        self.assertEqual(first[0]["retrieved"], ["alpha guide"])
        with redirect_stdout(io.StringIO()):
            resumed = run_eval.run_queries(config_fixture(), queries, self.root, delay=0)
            completed = run_eval.run_queries(config_fixture(), queries, self.root, delay=0)
        self.assertTrue(results_path.read_bytes().startswith(first_bytes))
        saved = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(saved, resumed)
        self.assertEqual(completed, resumed)
        self.assertEqual([record["query_id"] for record in saved], ["q1", "q2"])
        chats = [json.loads(request.content) for request in requests if request.url.path == "/chat"]
        self.assertEqual([body["message"] for body in chats], ["Question q1?", "Question q2?"])
        self.assertTrue(all(body["project_id"] == "alpha-project" for body in chats))
        self.assertTrue(all(client._client.is_closed for client in clients))

    def test_run_queries_missing_enterprise_raises_before_http(self):
        requests, _ = self.backend()
        with self.assertRaisesRegex(run_eval.EvalError, "no project configured for: Missing"):
            run_eval.run_queries(config_fixture(), [query_fixture(enterprise="Missing")], self.root, delay=0)
        self.assertEqual(requests, [])
        self.assertFalse((self.root / "results.jsonl").exists())


class IsolationTests(EvalTestCase):
    def setUp(self):
        super().setUp()
        self.queries = [query_fixture("a", "Alpha", expected=("alpha guide",)),
                        query_fixture("b", "Beta", expected=("beta guide",))]

    def run_checks(self, *, leak_account=None, accept_foreign=False, all_error_account=None,
                   denied_code="project_not_found"):
        def chat(account, body):
            if account == "alice" and body.get("project_id") == "beta-project":
                if accept_foreign:
                    return sse_response([("completed", {})])
                return httpx.Response(404, json={"detail": {"code": denied_code}})
            if account == all_error_account:
                return sse_response([("error", {"code": "provider_unavailable"})])
            title = "Beta Guide.md" if account == leak_account else "Public Guide.md"
            return sse_response([("citations", {"citations": [{"title": title}]}), ("completed", {})])

        requests, clients = self.backend(chat)
        checks = run_eval.run_isolation_checks(config_fixture(), self.queries, size=2, seed=7)
        self.assertTrue(all(client._client.is_closed for client in clients))
        return checks, requests

    def test_no_leaks_and_foreign_project_refused_passes(self):
        checks, requests = self.run_checks()
        self.assertEqual(len(checks), 3)
        self.assertTrue(all(check["passed"] for check in checks))
        self.assertTrue(all(not check["violations"] for check in checks))
        chats = [request for request in requests if request.url.path == "/chat"]
        self.assertEqual(len(chats), 4)
        outsider = [request for request in chats if request.headers["Cookie"] == "ruvie_session=outsider"]
        self.assertEqual(len(outsider), 2)
        self.assertTrue(all("project_id" not in json.loads(request.content) for request in outsider))

    def test_foreign_project_access_required_code_also_passes(self):
        checks, _ = self.run_checks(denied_code="project_access_required")
        self.assertTrue(all(check["passed"] for check in checks))

    def test_forbidden_title_in_home_project_fails(self):
        checks, _ = self.run_checks(leak_account="alice")
        self.assertFalse(checks[0]["passed"])
        self.assertEqual(checks[0]["violations"], [{"query_id": "b", "titles": ["beta guide"]}])
        self.assertTrue(checks[1]["passed"])
        self.assertTrue(checks[2]["passed"])

    def test_forbidden_title_for_outsider_fails(self):
        checks, _ = self.run_checks(leak_account="outsider")
        self.assertFalse(checks[2]["passed"])
        self.assertEqual(len(checks[2]["violations"]), 2)

    def test_foreign_project_accepted_fails_even_without_citations(self):
        checks, _ = self.run_checks(accept_foreign=True)
        self.assertFalse(checks[1]["passed"])
        self.assertEqual(checks[1]["violations"], [{"query_id": "b", "error": None, "titles": []}])

    def test_leak_checks_with_only_errors_do_not_pass(self):
        for account, index, error_count in (("alice", 0, 1), ("outsider", 2, 2)):
            with self.subTest(account=account):
                checks, _ = self.run_checks(all_error_account=account)
                self.assertFalse(checks[index]["passed"])
                self.assertEqual(checks[index]["violations"], [])
                self.assertEqual(len(checks[index]["errors"]), error_count)
                self.assertIn("0/", checks[index]["detail"])

    def test_missing_outsider_account_raises(self):
        config = config_fixture()
        del config["accounts"]["outsider"]
        with patch.object(run_eval, "sign_in") as sign_in:
            with self.assertRaisesRegex(run_eval.EvalError, "outsider"):
                run_eval.run_isolation_checks(config, self.queries, size=2, seed=7)
        sign_in.assert_not_called()


class ReportTests(EvalTestCase):
    def test_write_reports_creates_summaries_and_only_error_or_hit10_misses(self):
        records = [record_fixture("hit1"),
                   record_fixture("hit10", ranked=tuple(f"noise{i}" for i in range(9)) + ("alpha guide",)),
                   record_fixture("miss", ranked=()),
                   record_fixture("late", ranked=tuple(f"noise{i}" for i in range(10)) + ("alpha guide",)),
                   record_fixture("error", error="timeout")]
        records[2]["query"] = 'Question with comma, quote " and\nnewline?'
        original = copy.deepcopy(records)
        summary = run_eval.write_reports(self.root, records)
        self.assertEqual({path.name for path in self.root.iterdir()}, {"summary.json", "summary.md", "misses.csv"})
        self.assertEqual(json.loads((self.root / "summary.json").read_text(encoding="utf-8")), summary)
        markdown = (self.root / "summary.md").read_text(encoding="utf-8")
        for title in ("# Retrieval summary", "## Overall", "## By enterprise", "## By query type", "hit@10"):
            self.assertIn(title, markdown)
        with (self.root / "misses.csv").open(encoding="utf-8", newline="") as handle:
            misses = list(csv.DictReader(handle))
        self.assertEqual([row["query_id"] for row in misses], ["miss", "late", "error"])
        self.assertEqual(misses[0]["query"], records[2]["query"])
        self.assertEqual(misses[2]["error"], "timeout")
        self.assertEqual(records, original)


class MainTests(EvalTestCase):
    def test_main_missing_config_returns_two_without_outputs(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            status = run_eval.main(["--config", str(self.root / "missing.json"),
                                    "--output-dir", str(self.root / "output")])
        self.assertEqual(status, 2)
        self.assertIn("config not found", stderr.getvalue())
        self.assertFalse((self.root / "output").exists())

    def test_main_failed_isolation_returns_one(self):
        config_path = self.write_json("config.json", config_fixture())
        checks = [{"name": "foreign project", "passed": False, "detail": "accepted",
                   "violations": [{"query_id": "b"}]}]
        with patch.object(run_eval, "run_isolation_checks", return_value=checks) as isolation, \
                patch.object(run_eval, "_git_state", return_value={"ruvie_commit": "test", "ruvie_dirty": False}), \
                redirect_stdout(io.StringIO()):
            status = run_eval.main(["--config", str(config_path), "--isolation", "--isolation-size", "2",
                                    "--seed", "9", "--output-dir", str(self.root / "output")])
        self.assertEqual(status, 1)
        self.assertEqual(isolation.call_args.kwargs, {"size": 2, "seed": 9})
        run_dir, = (self.root / "output").iterdir()
        self.assertEqual(json.loads((run_dir / "isolation.json").read_text(encoding="utf-8")), checks)
        meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["mode"], "isolation")
        self.assertIn("finished_at", meta)

    def test_main_retrieval_writes_dataset_commit_and_selected_query_ids(self):
        config_path = self.write_json("config.json", config_fixture())
        queries = [query_fixture("q1"), query_fixture("q2"), query_fixture("q3")]
        records = [record_fixture("q1"), record_fixture("q3", ranked=())]
        with patch.object(run_eval, "load_queries", return_value=queries), \
                patch.object(run_eval, "run_queries", return_value=records) as run_queries, \
                patch.object(run_eval, "_git_state", return_value={"ruvie_commit": "test", "ruvie_dirty": False}), \
                redirect_stdout(io.StringIO()):
            status = run_eval.main(["--config", str(config_path), "--ids", "q3,q1", "--label", "unit test",
                                    "--output-dir", str(self.root / "output")])
        self.assertEqual(status, 0)
        run_dir, = (self.root / "output").iterdir()
        meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["dataset_commit"], "39071af3f4dd25e59f5c59a6f9b6e8e99cd643b3")
        self.assertEqual(meta["query_ids"], ["q1", "q3"])
        self.assertEqual(meta["mode"], "retrieval")
        self.assertIn("finished_at", meta)
        self.assertNotIn(PASSWORD, (run_dir / "run.json").read_text(encoding="utf-8"))
        run_queries.assert_called_once_with(config_fixture(), [queries[0], queries[2]], run_dir, delay=0.0)
        self.assertTrue((run_dir / "summary.json").is_file())


if __name__ == "__main__":
    unittest.main()
