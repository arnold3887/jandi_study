import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException
from fastapi.testclient import TestClient

import database
from attendance import KST
from main import app


class AccountLinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.env = patch.dict(os.environ, {"BASE_URL": "http://testserver", "GITHUB_CLIENT_ID": "test"})
        self.db.start()
        self.env.start()
        self.client = TestClient(app)
        self.client.__enter__()
        self.register("alice")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env.stop()
        self.db.stop()
        self.temp.cleanup()

    def register(self, username):
        response = self.client.post("/api/auth/register", json={"username": username, "password": "test-password-123"})
        self.assertEqual(response.status_code, 201)

    def start(self):
        response = self.client.post("/api/auth/github-link")
        self.assertEqual(response.status_code, 200)
        return parse_qs(urlparse(response.json()["url"]).query)["state"][0]

    def finish(self, state, github="octocat"):
        with patch("auth.exchange_code", return_value=github):
            return self.client.get(f"/api/auth/callback?code=ok&state={state}", follow_redirects=False)

    def manual(self, identity):
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO manual_attendance (identity, attendance_date, content, photo, updated_at) VALUES (?, ?, ?, ?, ?)",
                         (identity, datetime.now(KST).date().isoformat(), "공부", b"photo", "now"))

    def member(self, github):
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO members VALUES (?, ?)", (github, "now"))

    def test_link_combines_manual_and_push_across_graph_and_table(self):
        self.manual("local:alice")
        self.member("octocat")
        with patch("attendance.github_get", return_value=[]):
            before = self.client.get("/api/attendance/today").json()["members"][0]
        self.assertFalse(before["present"])
        state = self.start()
        self.assertEqual(self.finish(state).status_code, 303)
        self.assertEqual(self.client.get("/api/auth/me").json()["login"], "local:alice")
        self.assertEqual(self.client.get("/api/profiles/me").json()["verified_github"], "octocat")
        with patch("attendance.github_get", return_value=[]):
            after = self.client.get("/api/attendance/today").json()["members"][0]
        self.assertTrue(after["present"])
        self.assertTrue(after["manual_present"])
        self.assertFalse(after["github_present"])
        with patch("attendance_graph.github_get", return_value=[]):
            local = self.client.get("/api/attendance/graph/local:alice").json()
            github = self.client.get("/api/attendance/graph/octocat").json()
        self.assertTrue(local["days"][-1]["manual"])
        self.assertTrue(github["days"][-1]["manual"])
        self.assertEqual(local["github_status"], "ok")
        with patch("attendance.github_get", side_effect=HTTPException(502, "GitHub unavailable")):
            result = self.client.get("/api/attendance/today").json()["members"][0]
        self.assertTrue(result["present"])
        self.assertTrue(result["manual_present"])
        self.assertEqual(result["error"], "GitHub unavailable")
        self.assertEqual(self.finish(state).status_code, 400)

    def test_push_present_without_manual_and_no_unverified_matching(self):
        self.manual("local:alice")
        self.member("octocat")
        self.client.put("/api/profiles/me", json={"nickname": "alice", "github_username": "octocat"})
        event = {"type": "PushEvent", "created_at": datetime.now(KST).isoformat(), "repo": {"name": "a/b"}}
        with patch("attendance.github_get", return_value=[event]):
            result = self.client.get("/api/attendance/today").json()["members"][0]
        self.assertTrue(result["present"])
        self.assertFalse(result["manual_present"])
        self.assertTrue(result["github_present"])

    def test_link_state_bound_to_session_and_origin(self):
        self.assertEqual(self.client.post("/api/auth/github-link", headers={"Origin": "https://evil.example"}).status_code, 403)
        state = self.start()
        self.client.post("/api/auth/logout")
        self.register("bob")
        self.assertEqual(self.finish(state).status_code, 400)
        self.assertIsNone(self.client.get("/api/profiles/me").json()["verified_github"])

    def test_duplicate_github_is_rejected(self):
        self.assertEqual(self.finish(self.start()).status_code, 303)
        self.client.post("/api/auth/logout")
        self.register("bob")
        self.assertEqual(self.finish(self.start(), "Octocat").status_code, 409)
        self.assertIsNone(self.client.get("/api/profiles/me").json()["verified_github"])


if __name__ == "__main__":
    unittest.main()
