"""Verify that document reads release transactions and never write database rows."""
import unittest
from unittest.mock import Mock

from sqlalchemy import event, inspect, text

import test_f005_007_e2e as fixtures
from document_fixtures import make_document, seed_ready_chunks
from ruvie.services.documents.content import DocumentContentService, DocumentContentUnavailable
from ruvie.services.documents.retrieval import AuthorizedRetrievalService


class DocumentReadTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.F005007EndToEndTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.F005007EndToEndTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.engine = self.fixture.client.app.state.engine
        self.factory = self.fixture.client.app.state.session_factory
        with self.factory() as db:
            db.add(make_document("read-document", "project-alpha", "Read guide"))
            db.commit()
            seed_ready_chunks(db)

    def snapshot(self):
        """Return every stored row to detect writes beyond the document tables."""
        with self.engine.connect() as db:
            return {table: sorted(db.scalars(text(
                'SELECT to_jsonb(row)::text FROM "' + table + '" AS row')))
                    for table in inspect(self.engine).get_table_names()}

    def test_content_and_retrieval_release_transactions_without_writes(self):
        before = self.snapshot()
        statements = []

        def capture(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        self.addCleanup(lambda: event.remove(self.engine, "before_cursor_execute", capture)
                        if event.contains(self.engine, "before_cursor_execute", capture) else None)
        store = Mock()
        store.get.return_value = b"guide"
        with self.factory() as db:
            service = DocumentContentService(db, store)
            self.assertIsNone(service.read("alpha", "x" * 37))
            self.assertFalse(db.in_transaction())
            for actor, document in (("alpha", "missing"), ("beta", "read-document")):
                with self.subTest(actor=actor, document=document):
                    self.assertIsNone(service.read(actor, document))
                    self.assertFalse(db.in_transaction())
            store.get.assert_not_called()
            content = service.read("alpha", "read-document")
            self.assertFalse(db.in_transaction())
            self.assertEqual((content.filename, content.mime_type, content.content),
                             ("read-document.txt", "text/plain", b"guide"))
            store.get.side_effect = OSError("private storage failure")
            with self.assertRaises(DocumentContentUnavailable):
                service.read("alpha", "read-document")
            self.assertFalse(db.in_transaction())
            for actor, expected in (("alpha", ["read-document"]), ("beta", [])):
                with self.subTest(retrieval_actor=actor):
                    hits = AuthorizedRetrievalService(db).retrieve(actor, [0.1] * 1024)
                    self.assertFalse(db.in_transaction())
                    self.assertEqual([hit.document_id for hit in hits], expected)
                    if hits:
                        self.assertEqual(hits[0].text, "guide")
                        self.assertEqual(hits[0].citation.document_id, "read-document")
        self.assertTrue(statements)
        self.assertTrue(all(statement.lstrip().upper().startswith("SELECT")
                            for statement in statements), statements)
        event.remove(self.engine, "before_cursor_execute", capture)
        self.assertEqual(self.snapshot(), before)
