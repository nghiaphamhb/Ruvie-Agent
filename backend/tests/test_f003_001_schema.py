import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.models import Base


class IngestionSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_document_schema_does_not_require_provider_model_version(self) -> None:
        self.assertNotIn("document_revisions", Base.metadata.tables)
        self.assertNotIn("embedding_model_version", Base.metadata.tables["documents"].c)

    def test_chunk_ordinal_is_unique_and_offsets_and_pages_are_valid_per_document(self) -> None:
        self.assertIn("document_chunks", Base.metadata.tables)
        Base.metadata.create_all(self.engine)

        chunks = Base.metadata.tables["document_chunks"]
        names = {constraint.name for constraint in chunks.constraints}
        self.assertLessEqual(
            {"uq_document_chunk_document_ordinal", "ck_document_chunk_offsets", "ck_document_chunk_pages"}, names
        )

    def test_chunks_and_jobs_follow_their_document_only(self) -> None:
        """Replace the old chunk/revision project check: scope now lives only on the document."""
        chunks = Base.metadata.tables["document_chunks"]
        jobs = Base.metadata.tables["ingestion_jobs"]
        for column in ("project_id", "scope", "document_revision_id", "software", "software_version"):
            self.assertNotIn(column, chunks.c)
            self.assertNotIn(column, jobs.c)
        for table, name in ((chunks, "fk_document_chunks_document_id"), (jobs, "fk_ingestion_jobs_document_id")):
            with self.subTest(table=table.name):
                keys = {key.name: key for key in table.foreign_key_constraints}
                self.assertEqual([column.name for column in keys[name].columns], ["document_id"])
                self.assertEqual(keys[name].referred_table.name, "documents")
                self.assertEqual(keys[name].ondelete, "CASCADE")
                self.assertFalse(table.c.document_id.nullable)
        unique = {constraint.name: [column.name for column in constraint.columns]
                  for constraint in jobs.constraints if constraint.name == "uq_ingestion_job_document"}
        self.assertEqual(unique, {"uq_ingestion_job_document": ["document_id"]})


if __name__ == "__main__":
    unittest.main()
