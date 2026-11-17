import base64
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import database
from attendance import check_one
from auth import create_session
from main import app


def image_data(format="PNG"):
    output = BytesIO()
    Image.new("RGB", (20, 10), "green").save(output, format=format)
    return base64.b64encode(output.getvalue()).decode("ascii")


class ManualAttendanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.db_patch.start()
        self.env_patch = patch.dict(os.environ, {"BASE_URL": "http://testserver"})
        self.env_patch.start()
        self.client = TestClient(app)
        self.client.__enter__()
        with closing(sqlite3.connect(database.DB_PATH)) as conn, conn:
            self.alice = create_session(conn, "local:alice")
            self.bob = create_session(conn, "local:bob")
            self.github = create_session(conn, "alice")
            conn.execute("INSERT INTO user_profiles (identity, nickname) VALUES (?, ?)", ("local:alice", "앨리스"))

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def login(self, token):
        self.client.cookies.clear()
        self.client.cookies.set("session", token)

    def test_submit_update_public_and_isolation(self):
        data = {"content": "  파이썬 공부  ", "photo": image_data()}
        self.assertEqual(self.client.put("/api/attendance/manual/today", json=data).status_code, 401)
        self.login(self.alice)
        with patch("manual_attendance.today", return_value="2026-11-17"):
            self.assertEqual(self.client.put("/api/attendance/manual/today", json=data).json(),
                             {"date": "2026-11-17", "status": "present"})
            listed = self.client.get("/api/attendance/manual/today").json()
            self.assertEqual(len(listed["entries"]), 1)
            entry = listed["entries"][0]
            self.assertEqual((entry["nickname"], entry["content"]), ("앨리스", "파이썬 공부"))
            photo = self.client.get(f"/api/attendance/manual/{entry['id']}/photo")
            self.assertEqual(photo.headers["content-type"], "image/jpeg")
            self.assertEqual(photo.headers["cache-control"], "no-store")
            self.assertEqual(self.client.put("/api/attendance/manual/today", json={"content": "수정"}).status_code, 200)
            self.assertEqual(self.client.get(f"/api/attendance/manual/{entry['id']}/photo").content, photo.content)
            self.login(self.bob)
            self.assertEqual(self.client.put("/api/attendance/manual/today", json={"content": "수정"}).status_code, 422)
            self.assertEqual(self.client.put("/api/attendance/manual/today", json=data).status_code, 200)
            self.login(self.github)
            self.assertEqual(self.client.put("/api/attendance/manual/today", json=data).status_code, 200)
            self.client.cookies.clear()
            entries = self.client.get("/api/attendance/manual/today").json()["entries"]
            self.assertEqual(len(entries), 3)
            self.assertEqual(next(e for e in entries if e["identity"] == "local:alice")["content"], "수정")
            self.assertEqual(self.client.get(f"/api/attendance/manual/{entry['id']}/photo").status_code, 200)
        with patch("manual_attendance.today", return_value="2026-11-18"):
            self.login(self.alice)
            self.assertEqual(self.client.get("/api/attendance/manual/today").json()["entries"], [])
            self.assertEqual(self.client.put("/api/attendance/manual/today", json={"content": "새 날"}).status_code, 422)
            self.assertEqual(self.client.put("/api/attendance/manual/today", json=data).status_code, 200)

    def test_invalid_images_and_origin(self):
        self.login(self.alice)
        url = "/api/attendance/manual/today"
        self.assertEqual(self.client.put(url, json={"content": " " , "photo": image_data()}).status_code, 422)
        self.assertEqual(self.client.put(url, json={"content": "학습"}).status_code, 422)
        self.assertEqual(self.client.put(url, json={"content": "학습", "photo": "%%"}).status_code, 422)
        self.assertEqual(self.client.put(url, json={"content": "학습", "photo": base64.b64encode(b"not an image").decode()}).status_code, 422)
        self.assertEqual(self.client.put(url, json={"content": "학습", "photo": image_data("GIF")}).status_code, 422)
        oversized = base64.b64encode(b"x" * (2 * 1024 * 1024 + 1)).decode()
        self.assertEqual(self.client.put(url, json={"content": "학습", "photo": oversized}).status_code, 413)
        self.assertEqual(self.client.put(url, content=b"x" * (3 * 1024 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.client.put(url, headers={"Origin": "https://evil.example"},
                                         json={"content": "학습", "photo": image_data()}).status_code, 403)
        self.assertEqual(self.client.get("/api/attendance/manual/999/photo").status_code, 404)


class GithubAttendanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_github_push_and_korean_date(self):
        from datetime import date
        events = [
            {"type": "PushEvent", "created_at": "2026-11-16T15:00:00Z", "repo": {"name": "a/b"}},
            {"type": "PushEvent", "created_at": "2026-11-16T14:59:59Z", "repo": {"name": "a/b"}},
        ]
        with patch("attendance.github_get", return_value=events):
            result = await check_one("alice", date(2026, 11, 17))
        self.assertTrue(result["present"])
        self.assertEqual(result["push_count"], 1)


if __name__ == "__main__":
    unittest.main()
