import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.models import Base


class IngestionSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_revision_schema_does_not_require_provider_model_version(self) -> None:
        revision = Base.metadata.tables["document_revisions"]
        self.assertNotIn("embedding_model_version", revision.c)

    def test_chunk_ordinal_is_unique_and_offsets_are_valid_per_revision(self) -> None:
        self.assertIn("document_chunks", Base.metadata.tables)
        Base.metadata.create_all(self.engine)

        chunks = Base.metadata.tables["document_chunks"]
        self.assertTrue(
            any(constraint.name == "uq_document_chunk_revision_ordinal" for constraint in chunks.constraints)
        )
        self.assertTrue(any(constraint.name == "ck_document_chunk_offsets" for constraint in chunks.constraints))


if __name__ == "__main__":
    unittest.main()
