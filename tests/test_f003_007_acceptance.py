import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "backend"))
from ruvie.services.documents.retrieval import AuthorizedScope, PgvectorChunkRepository
from ruvie.models import Base, Membership, Project, User
from document_fixtures import make_document, seed_ready_chunks


class F003AcceptanceTests(unittest.TestCase):
    def test_project_membership_limits_vector_chunks(self) -> None:
        engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON")); Base.metadata.create_all(engine)
        with Session(engine) as s:
            s.add_all((User(id="u",email="u@example.com",display_name="U"),Project(id="a",code="a",name="Alpha"),Project(id="b",code="b",name="Beta"))); s.commit()
            s.add(Membership(id="m",user_id="u",project_id="a")); s.add_all((make_document("da","a","Alpha"),make_document("bg","b","Granted"),make_document("bp","b","Private"))); s.commit()
            seed_ready_chunks(s)
            chunks = PgvectorChunkRepository(s).search(AuthorizedScope.for_user("u"), [0.0]*1024)
            self.assertEqual({chunk.id for chunk in chunks}, {"chunk-da"})
        engine.dispose()


if __name__ == "__main__": unittest.main()
