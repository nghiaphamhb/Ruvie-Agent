import sys
from pathlib import Path
import unittest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT / "backend"))
from ruvie.services.documents.retrieval import AuthorizedScope, PgvectorChunkRepository
from ruvie.models import Base, Membership, Project, User
from document_fixtures import make_document, seed_ready_chunks

class VectorSearchTests(unittest.TestCase):
    def test_scope_excludes_ready_chunks_from_another_project(self) -> None:
        engine = create_engine("sqlite+pysqlite:///:memory:"); event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON")); Base.metadata.create_all(engine)
        with Session(engine) as s:
            s.add_all((User(id="u",email="u@x",display_name="U"),Project(id="a",code="a",name="A"),Project(id="b",code="b",name="B"))); s.commit(); s.add(Membership(id="m",user_id="u",project_id="a")); s.add_all((make_document("da","a","A"),make_document("db","b","B"))); s.commit()
            seed_ready_chunks(s)
            self.assertEqual([c.id for c in PgvectorChunkRepository(s).search(AuthorizedScope.for_user("u"),[0.0]*1024)],["chunk-da"])
        engine.dispose()
