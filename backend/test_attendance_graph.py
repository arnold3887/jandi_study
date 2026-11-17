import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import database
from auth import create_session
from main import app


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.db.start()
        self.env = patch.dict(os.environ, {"BASE_URL": "http://testserver"})
        self.env.start()
        self.clock = patch("attendance_graph.current_date", return_value=date(2026, 11, 17))
        self.clock.start()
        self.client = TestClient(app)
        self.client.__enter__()
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO user_profiles (identity,nickname,github_username) VALUES (?,?,?)",
                         ("local:alice", "앨리스", "someone"))
            conn.execute("INSERT INTO manual_attendance (identity,attendance_date,content,photo,updated_at) VALUES (?,?,?,?,?)",
                         ("local:alice", "2026-10-19", "내용", b"x", "now"))
            conn.execute("INSERT INTO manual_attendance (identity,attendance_date,content,photo,updated_at) VALUES (?,?,?,?,?)",
                         ("local:alice", "2026-11-17", "내용", b"x", "now"))
            self.session = create_session(conn, "octocat")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.clock.stop()
        self.env.stop()
        self.db.stop()
        self.temp.cleanup()

    def test_local_graph_and_unverified_github(self):
        with patch("attendance_graph.github_get") as fetch:
            response = self.client.get("/api/attendance/graph/local:alice")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual((data["start"], data["end"], len(data["days"])), ("2026-10-19", "2026-11-17", 30))
        self.assertTrue(data["days"][0]["manual"])
        self.assertTrue(data["days"][-1]["manual"])
        self.assertFalse(data["days"][1]["manual"])
        self.assertEqual(data["github_status"], "not_linked")
        fetch.assert_not_called()
        self.assertEqual(self.client.get("/api/attendance/graph/local:missing").status_code, 404)

    def test_legacy_session_verified_and_kst_date(self):
        with patch("attendance_graph.github_get") as fetch:
            self.assertEqual(self.client.get("/api/attendance/graph/octocat").json()["github_status"], "not_linked")
            fetch.assert_not_called()
        self.client.cookies.set("session", self.session)
        self.assertEqual(self.client.get("/api/auth/me").json()["login"], "octocat")
        events = [
            {"type": "PushEvent", "created_at": "2026-11-16T15:00:00Z"},
            {"type": "PushEvent", "created_at": "2026-11-16T14:59:59Z"},
            {"type": "WatchEvent", "created_at": "2026-11-16T15:00:00Z"},
        ]
        with patch("attendance_graph.github_get", return_value=events):
            data = self.client.get("/api/attendance/graph/octocat").json()
        self.assertEqual(data["github_status"], "ok")
        self.assertTrue(data["days"][-1]["github"])
        self.assertTrue(data["days"][-2]["github"])
        self.assertFalse(data["days"][0]["github"])

    def test_oauth_verifies_and_combines_sources(self):
        self.client.cookies.set("oauth_state", "state")
        with patch("auth.exchange_code", return_value="octocat"):
            self.assertEqual(self.client.get("/api/auth/callback?code=ok&state=state", follow_redirects=False).status_code, 307)
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO manual_attendance (identity,attendance_date,content,photo,updated_at) VALUES (?,?,?,?,?)",
                         ("octocat", "2026-11-17", "내용", b"x", "now"))
        with patch("attendance_graph.github_get", return_value=[
            {"type": "PushEvent", "created_at": "2026-11-17T00:00:00Z"}
        ]):
            data = self.client.get("/api/attendance/graph/octocat").json()
        self.assertTrue(data["days"][-1]["manual"])
        self.assertTrue(data["days"][-1]["github"])

    def test_error_keeps_manual_and_marks_unknown(self):
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO verified_github_accounts VALUES (?)", ("octocat",))
            conn.execute("INSERT INTO manual_attendance (identity,attendance_date,content,photo,updated_at) VALUES (?,?,?,?,?)",
                         ("octocat", "2026-11-17", "내용", b"x", "now"))
        with patch("attendance_graph.github_get", side_effect=HTTPException(429, "limit")):
            data = self.client.get("/api/attendance/graph/octocat").json()
        self.assertEqual(data["github_status"], "error")
        self.assertTrue(all(day["github_unknown"] for day in data["days"]))
        self.assertTrue(data["days"][-1]["manual"])

    def test_pagination_truncation(self):
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO verified_github_accounts VALUES (?)", ("octocat",))
        page = [{"type": "PushEvent", "created_at": "2026-11-10T12:00:00Z"}] * 100
        with patch("attendance_graph.github_get", return_value=page) as fetch:
            data = self.client.get("/api/attendance/graph/octocat").json()
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(data["github_status"], "partial")
        by_date = {day["date"]: day for day in data["days"]}
        self.assertTrue(by_date["2026-11-10"]["github_unknown"])
        self.assertTrue(by_date["2026-11-10"]["github"])
        self.assertFalse(by_date["2026-11-11"]["github_unknown"])


if __name__ == "__main__":
    unittest.main()
