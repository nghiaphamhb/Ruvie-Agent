import sys
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.api.projects import router as projects_router
from ruvie.dependencies import get_session
from ruvie.models import Base, Membership, Project, User
from ruvie.services.auth import AuthService


class F005005ApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(self.engine)
        app = FastAPI()
        app.include_router(projects_router)
        app.state.session_factory = self.factory
        app.state.settings = type("Settings", (), {
            "auth_allowed_origins": ("http://localhost:5173",),
            "embedding_profile": type("Profile", (), {"model_id": "test-model", "dimension": 1024, "distance_metric": "cosine"})(),
        })()
        app.dependency_overrides[get_session] = self.session_dependency
        self.client = TestClient(app, raise_server_exceptions=False)
        with self.factory() as db:
            db.add_all((
                User(id="uploader", email="uploader@example.test", display_name="Uploader"),
                User(id="reader", email="reader@example.test", display_name="Reader"),
                User(id="outsider", email="outsider@example.test", display_name="Outsider"),
                Project(id="project-a", code="alpha", name="Alpha"),
                Project(id="project-b", code="beta", name="Beta"),
            ))
            db.commit()
            db.add_all((
                Membership(id="member-uploader", user_id="uploader", project_id="project-a"),
                Membership(id="member-reader", user_id="reader", project_id="project-a"),
            ))
            db.commit()
            self.tokens = {
                user: AuthService(db).create_session(user).token
                for user in ("uploader", "reader", "outsider")
            }

    def tearDown(self):
        self.client.close()
        self.engine.dispose()

    def session_dependency(self):
        with self.factory() as db:
            yield db

    def headers(self, user="uploader", *, csrf=True, origin=True):
        headers = {"Cookie": f"ruvie_session={self.tokens[user]}"}
        if csrf:
            with self.factory() as db:
                headers["X-CSRF-Token"] = AuthService(db).resolve_session(self.tokens[user]).csrf_token
        if origin:
            headers["Origin"] = "http://localhost:5173"
        return headers


    def test_project_list_contains_only_projects_the_user_belongs_to(self):
        response = self.client.get("/projects", headers=self.headers())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": [{
            "id": "project-a", "code": "alpha", "name": "Alpha", "archived": False,
            "description": "", "member_count": 2, "document_count": 0,
        }]})


if __name__ == "__main__":
    unittest.main()
