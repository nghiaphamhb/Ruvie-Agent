"""Verify BE022-006: the worker processes company documents and chat can cite them."""
import json
import unittest
from uuid import uuid4

from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from ruvie.models import Document, DocumentChunk, IngestionJob, IngestionJobState
from ruvie.services.documents.citation import CitationBuilder

READY_TEXT = b"COMPANY_HANDBOOK_SECRET: badges are collected at the front desk."
PENDING_TEXT = b"COMPANY_DRAFT_SECRET: this draft is not processed yet."


def citations_in(stream: str) -> list[dict]:
    """Return every citation object found in the SSE ``citations`` events."""
    found, lines = [], stream.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == "event: citations":
            data = next(l for l in lines[index + 1:] if l.startswith("data:"))
            payload = json.loads(data[len("data:"):])
            stack = [payload]
            while stack:
                value = stack.pop()
                if isinstance(value, dict):
                    if "citation_id" in value:
                        found.append(value)
                    stack.extend(value.values())
                elif isinstance(value, list):
                    stack.extend(value)
    return found


class CitationBuilderTests(unittest.TestCase):
    def test_citation_id_is_document_and_chunk_without_software(self):
        citation = CitationBuilder.build("d", "c", 0, 0, 4, None, None, "T", "h").to_dict()
        self.assertEqual(citation["citation_id"], "d:c")
        self.assertEqual((citation["page_start"], citation["page_end"]), (None, None))
        for removed in ("revision_id", "software", "software_version"):
            self.assertNotIn(removed, citation)


class CompanyIngestionTests(unittest.TestCase):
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
        with self.factory() as db:
            db.execute(text("UPDATE users SET system_role = 'admin' WHERE id = 'alpha'"))
            db.commit()
        self.admin_csrf, self.admin_token = self.fixture._login("alpha@example.test")

    def upload(self, title, content, filename="handbook.txt"):
        self.fixture._use_session(self.admin_token)
        response = self.client.post(
            "/admin/documents/company",
            headers={"Origin": fixtures.ORIGIN, "X-CSRF-Token": self.admin_csrf},
            data={"title": title, "request_id": str(uuid4())},
            files={"file": (filename, content, "application/octet-stream")},
        )
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["document"]["document_id"]

    def run_worker_until_idle(self, limit=10):
        for _ in range(limit):
            if self.fixture._run_worker_once() is None:
                return
        self.fail("worker did not become idle")

    def status(self, document_id):
        return self.client.get(f"/documents/{document_id}/status").json()

    def test_worker_makes_company_document_ready_with_pinned_profile(self):
        document_id = self.upload("Handbook", READY_TEXT)
        self.assertEqual(self.status(document_id)["status"], "pending")
        self.run_worker_until_idle()
        self.assertEqual(self.status(document_id), {"document_id": document_id, "status": "ready", "error_code": None})
        with self.factory() as db:
            chunks = list(db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == document_id)))
            self.assertTrue(chunks)
            for chunk in chunks:
                self.assertEqual(len(chunk.embedding), 1024)
                # Plain text has no pages.
                self.assertEqual((chunk.page_start, chunk.page_end), (None, None))
            self.assertEqual(db.get(Document, document_id).embedding_model_id, "baai/bge-m3")
            job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
            self.assertEqual((job.state, job.error_code), (IngestionJobState.READY, None))

    def test_unreadable_pdf_fails_with_safe_error_code(self):
        document_id = self.upload("Broken", b"%PDF-1.4 this is not a real pdf", "broken.pdf")
        self.run_worker_until_idle()
        status = self.status(document_id)
        self.assertEqual(status["status"], "failed", status)
        self.assertRegex(status["error_code"] or "", r"^[a-z0-9_]{1,64}$")
        listed = self.client.get("/documents?library=company").json()["items"]
        self.assertEqual([(i["status"], i["error_code"]) for i in listed], [("failed", status["error_code"])])
        with self.factory() as db:
            self.assertEqual(db.scalar(select(DocumentChunk.id).where(DocumentChunk.document_id == document_id)), None)

    def test_chat_uses_ready_company_document_with_valid_citation_only(self):
        ready_id = self.upload("Handbook", READY_TEXT)
        self.run_worker_until_idle()
        pending_id = self.upload("Draft", PENDING_TEXT, "draft.txt")
        # A regular active user, not a member of any project holding these documents.
        beta_csrf, _ = self.fixture._login("beta@example.test")
        response = self.client.post(
            "/chat", headers={"Origin": fixtures.ORIGIN, "X-CSRF-Token": beta_csrf},
            json={"request_id": str(uuid4()), "message": "Where are badges collected?"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("event: completed", response.text)
        prompt = str(self.fixture.provider_state.prompts[-1])
        self.assertIn("COMPANY_HANDBOOK_SECRET", prompt)
        self.assertNotIn("COMPANY_DRAFT_SECRET", prompt)
        citations = citations_in(response.text)
        self.assertTrue(citations, response.text)
        self.assertEqual({c["document_id"] for c in citations}, {ready_id})
        self.assertNotIn(pending_id, response.text)
        for citation in citations:
            # The frontend citation validator requires these text fields and nullable pages.
            for field in ("citation_id", "document_id", "chunk_id", "title", "source_hash"):
                self.assertIsInstance(citation[field], str, field)
            self.assertEqual(citation["citation_id"], f"{citation['document_id']}:{citation['chunk_id']}")
            self.assertEqual((citation["page_start"], citation["page_end"]), (None, None))
            for removed in ("revision_id", "software", "software_version"):
                self.assertNotIn(removed, citation)
            self.assertEqual(citation["title"], "Handbook")
        for secret in ("blob", "file://"):
            self.assertNotIn(secret, response.text)


if __name__ == "__main__":
    unittest.main()
