import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import database
from main import app


ROLES = (
    "프론트엔드",
    "백엔드",
    "디자인",
    "기획",
    "데이터/AI",
    "발표자료",
    "자료조사",
    "발표",
    "기타",
)


class PostRoleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.db_patch.start()
        self.env_patch = patch.dict(os.environ, {"BASE_URL": "http://testserver"})
        self.env_patch.start()
        self.client = TestClient(app)
        self.client.__enter__()
        self.assertEqual(
            self.client.post(
                "/api/auth/register",
                json={"username": "student", "password": "a secure password"},
            ).status_code,
            201,
        )

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def test_all_form_roles_can_be_created_and_filtered(self):
        for role in ROLES:
            with self.subTest(role=role):
                response = self.client.post(
                    "/api/posts",
                    json={"title": "스터디 모집", "role": role, "content": "함께 공부해요"},
                )
                self.assertEqual(response.status_code, 201, response.text)

                filtered = self.client.get("/api/posts", params={"role": role})
                self.assertEqual(filtered.status_code, 200)
                self.assertEqual([post["role"] for post in filtered.json()], [role])

    def test_unknown_role_is_rejected(self):
        response = self.client.post(
            "/api/posts",
            json={"title": "스터디 모집", "role": "기타 업무", "content": "함께 공부해요"},
        )
        self.assertEqual(response.status_code, 422)
