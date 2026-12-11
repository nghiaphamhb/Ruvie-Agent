"""Verify BE022-004: the company library list, now GET /documents?library=company (FE024-001)."""
import base64
from datetime import datetime, timedelta, timezone
import json
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_document, insert_job
from ruvie import main

URL = "/documents"
BASE = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)


def add_company_document(db, document_id, title, minutes, *, job_state="pending",
                         error_code=None, uploader="alpha"):
    """Insert a company document with its ingestion job at a fixed upload time."""
    insert_document(db, document_id, "company", None, uploader=uploader, upload_request_id=document_id)
    db.execute(text("UPDATE documents SET title = :title, original_filename = 'f.pdf', created_at = :created_at "
                    "WHERE id = :id"),
               {"id": document_id, "title": title, "created_at": BASE + timedelta(minutes=minutes)})
    insert_job(db, document_id, job_state, error_code)


class CompanyListApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.F005007EndToEndTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixtures.F005007EndToEndTests.tearDownClass()

    def setUp(self):
        self.fixture = fixtures.F005007EndToEndTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.client = self.fixture.client
        self.factory = self.client.app.state.session_factory
        self.fixture._login("beta@example.test")

    def seed(self, *documents):
        with self.factory() as db:
            for args, kwargs in documents:
                add_company_document(db, *args, **kwargs)
            db.commit()

    def get(self, **params):
        return self.client.get(URL, params={"library": "company", **params})

    def ids(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return [item["document_id"] for item in response.json()["items"]]

    def assert_invalid(self, response):
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json(), {"detail": {"code": "validation_error"}})

    def test_lists_newest_first_with_public_fields_only(self):
        self.seed(((("old", "Old guide", 1), {})), ((("new", "New guide", 5), {})),
                  ((("tie-a", "Tie A", 3), {})), ((("tie-b", "Tie B", 3), {})))
        with self.factory() as db:
            insert_document(db, "project-doc", "project", "project-beta")
            db.commit()
        response = self.get()
        self.assertEqual(self.ids(response), ["new", "tie-b", "tie-a", "old"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIsNone(response.json()["next_cursor"])
        item = response.json()["items"][0]
        self.assertEqual(set(item), {"document_id", "title", "original_filename", "mime_type", "size_bytes",
                                     "status", "uploaded_at", "uploader", "error_code", "library"})
        self.assertEqual(item["library"], {"type": "company", "project": None})
        self.assertEqual(item["uploader"], {"id": "alpha", "display_name": "Alpha"})
        self.assertEqual(datetime.fromisoformat(item["uploaded_at"]), BASE + timedelta(minutes=5))
        for secret in ("blob", "file://", "project-doc", "project-beta", "@example.test", "embedding"):
            self.assertNotIn(secret, response.text)

    def test_pages_cover_every_document_once(self):
        self.seed(*[(((f"doc-{n:02d}", f"Doc {n}", n % 7), {})) for n in range(25)])
        first = self.get()
        self.assertEqual(len(self.ids(first)), 20)
        cursor = first.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        second = self.get(cursor=cursor)
        self.assertEqual(len(self.ids(second)), 5)
        self.assertIsNone(second.json()["next_cursor"])
        self.assertEqual(sorted(self.ids(first) + self.ids(second)), [f"doc-{n:02d}" for n in range(25)])
        collected, cursor = [], None
        while True:
            page = self.get(limit=3, **({"cursor": cursor} if cursor else {}))
            collected += self.ids(page)
            cursor = page.json()["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(collected, self.ids(first) + self.ids(second))

    def test_query_matches_title_case_insensitively_and_literally(self):
        self.seed(((("a", "Quy Trình An Toàn", 1), {})), ((("b", "100% Safety", 2), {})),
                  ((("c", "Other", 3), {})), ((("d", "a_b plan", 4), {})), ((("e", "axb plan", 5), {})))
        self.assertEqual(self.ids(self.get(query="  quy trình ")), ["a"])
        self.assertEqual(self.ids(self.get(query="SAFETY")), ["b"])
        self.assertEqual(self.ids(self.get(query="%")), ["b"])
        self.assertEqual(self.ids(self.get(query="a_b")), ["d"])
        self.assertEqual(self.ids(self.get(query="missing")), [])

    def test_status_filter_matches_mapping_and_hides_unsafe_error_codes(self):
        self.seed(((("p", "P", 1), {})),
                  ((("r", "R", 2), {"job_state": "running"})),
                  ((("ok", "OK", 3), {"job_state": "ready"})),
                  ((("f", "F", 4), {"job_state": "failed", "error_code": "pdf_unreadable"})),
                  ((("x", "X", 5), {"job_state": "failed"})))
        # The database rejects unsafe error codes, so they can never reach the response.
        with self.factory() as db, self.assertRaises(IntegrityError):
            db.execute(text("UPDATE ingestion_jobs SET error_code = 'Traceback: /etc' WHERE id = 'job-x'"))
            db.commit()
        expected = {"pending": ["p"], "running": ["r"], "ready": ["ok"], "failed": ["x", "f"]}
        for status, ids in expected.items():
            with self.subTest(status=status):
                response = self.get(status=status)
                self.assertEqual(self.ids(response), ids)
                self.assertEqual({item["status"] for item in response.json()["items"]}, {status})
        errors = {item["document_id"]: item["error_code"] for item in self.get().json()["items"]}
        self.assertEqual((errors["f"], errors["x"], errors["p"]), ("pdf_unreadable", None, None))
        self.assertNotIn("Traceback", self.get().text)

    def test_invalid_parameters_return_validation_error(self):
        self.seed(((("a", "A", 1), {})),)
        forged = base64.urlsafe_b64encode(json.dumps(["not-a-date", "a"]).encode()).decode()
        naive = base64.urlsafe_b64encode(json.dumps(["2026-12-01T08:00:00", "a"]).encode()).decode()
        for params in ({"status": "done"}, {"cursor": "%%%"}, {"cursor": "bm90IGpzb24"},
                       {"cursor": forged}, {"cursor": naive}, {"cursor": "x" * 300},
                       {"limit": "0"}, {"limit": "21"}, {"limit": "abc"}, {"query": "q" * 501}):
            with self.subTest(params=params):
                self.assert_invalid(self.get(**params))

    def test_deleted_uploader_is_null_and_document_still_listed(self):
        self.seed(((("a", "A", 1), {})),)
        with self.factory() as db:
            db.execute(text("UPDATE documents SET uploaded_by_user_id = NULL"))
            db.commit()
        response = self.get()
        self.assertEqual(self.ids(response), ["a"])
        self.assertIsNone(response.json()["items"][0]["uploader"])

    def test_signed_out_and_deactivated_users_cannot_list(self):
        self.seed(((("a", "A", 1), {})),)
        with TestClient(main.app, base_url=fixtures.ORIGIN) as anonymous:
            response = anonymous.get(URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": {"code": "authentication_required"}})
        with self.factory() as db:
            db.execute(text("UPDATE users SET is_active = false WHERE id = 'beta'"))
            db.commit()
        response = self.get()
        self.assertEqual(response.status_code, 401, response.text)
        self.assertNotIn('"a"', response.text)


if __name__ == "__main__":
    unittest.main()
