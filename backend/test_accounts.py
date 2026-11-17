import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import database
from auth import create_session
from main import app


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.db_patch.start()
        self.env_patch = patch.dict(os.environ, {"BASE_URL": "http://testserver"})
        self.env_patch.start()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def register(self, username="alice"):
        return self.client.post("/api/auth/register", json={"username": username, "password": "a secure password"})

    def test_registration_login_and_public_profile(self):
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.client.get("/api/auth/me").json()["login"], "local:alice")
        conn = sqlite3.connect(database.DB_PATH)
        stored = conn.execute("SELECT password_hash FROM local_accounts").fetchone()[0]
        conn.close()
        self.assertNotIn("a secure password", stored)
        profile = {"nickname": "스터디", "bio": "안녕하세요", "school": "학교",
                   "interests": "웹", "role": "백엔드", "github_username": "alice"}
        self.assertEqual(self.client.put("/api/profiles/me", json=profile).status_code, 200)
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/profiles/users/local:alice").json()["nickname"], "스터디")
        self.assertEqual(self.client.get("/api/profiles/me").status_code, 401)
        self.assertEqual(self.client.post("/api/auth/password-login", json={"username": "alice", "password": "wrong password"}).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/password-login", json={"username": "ALICE", "password": "a secure password"}).status_code, 200)
        self.assertEqual(self.register("ALICE").status_code, 409)

    def test_validation_and_cross_origin(self):
        self.assertEqual(self.client.post("/api/auth/register", json={"username": "a", "password": "short"}).status_code, 422)
        self.assertEqual(self.client.post("/api/auth/register", headers={"Origin": "https://evil.example"},
                                          json={"username": "alice", "password": "a secure password"}).status_code, 403)
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.client.put("/api/profiles/me", json={"nickname": "  "}).status_code, 422)
        self.assertEqual(self.client.put("/api/profiles/me", json={"nickname": "x", "github_username": "../x"}).status_code, 422)
        self.assertEqual(self.client.put("/api/profiles/me", headers={"Origin": "https://evil.example"},
                                         json={"nickname": "x"}).status_code, 403)
        self.assertEqual(self.client.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.get("/api/profiles/users/local:missing").status_code, 404)

    def test_legacy_github_and_local_ownership_are_separate(self):
        conn = sqlite3.connect(database.DB_PATH)
        conn.execute("INSERT INTO posts (title, role, github, content, created_at) VALUES (?, ?, ?, ?, ?)",
                     ("old", "백엔드", "alice", "내용", "2024-01-01T00:00:00+00:00"))
        legacy_session = create_session(conn, "alice")
        conn.commit()
        conn.close()
        self.client.cookies.clear()
        self.client.cookies.set("session", legacy_session)
        self.assertEqual(self.client.get("/api/auth/me").json()["login"], "alice")
        self.assertEqual(self.client.get("/api/profiles/users/alice").json()["github_username"], "alice")
        self.assertEqual(self.client.put("/api/profiles/me", json={"nickname": "GitHub 작성자"}).status_code, 200)
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.client.delete("/api/posts/1").status_code, 403)
        payload = {"title": "new", "role": "백엔드", "content": "내용", "discord_requested": True}
        post = self.client.post("/api/posts", json=payload).json()
        self.assertEqual(post["github"], "local:alice")
        self.assertEqual(self.client.get("/api/posts").json()[0]["author_name"], "alice")
        self.client.cookies.clear()
        self.client.cookies.set("session", legacy_session)
        self.assertEqual(self.client.delete(f"/api/posts/{post['id']}").status_code, 403)
        self.assertEqual(self.client.post(f"/api/discord/posts/{post['id']}/create").status_code, 403)
        self.assertEqual(self.client.delete("/api/posts/1").status_code, 204)

    def test_github_oauth_still_creates_session(self):
        with patch("auth.exchange_code", return_value="octocat"):
            self.client.cookies.set("oauth_state", "state")
            response = self.client.get("/api/auth/callback?code=ok&state=state", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(self.client.get("/api/auth/me").json()["login"], "octocat")

    def test_frontend_cache_revalidation(self):
        for path in ("/", "/index.html", "/account.html", "/board.html", "/profile.html", "/attendance.html"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-cache")
            self.assertIn('common.js?v=accounts1', response.text)
        for path in ("/common.js?v=accounts1", "/style.css"):
            self.assertEqual(self.client.get(path).headers["cache-control"], "no-cache")
        self.assertNotIn("cache-control", self.client.get("/health").headers)

    def test_rate_limit(self):
        for _ in range(10):
            self.assertEqual(self.client.post("/api/auth/password-login", json={"username": "alice", "password": "a secure password"}).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/password-login", json={"username": "alice", "password": "a secure password"}).status_code, 429)

    def test_existing_database_is_preserved(self):
        legacy_path = Path(self.temp.name) / "legacy.db"
        with closing(sqlite3.connect(legacy_path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE posts (id INTEGER PRIMARY KEY, title TEXT NOT NULL, role TEXT NOT NULL,
                    github TEXT NOT NULL, content TEXT NOT NULL, kakao_url TEXT, created_at TEXT NOT NULL);
                CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, github TEXT NOT NULL, expires_at TEXT NOT NULL);
                INSERT INTO posts VALUES (1, 'old', '백엔드', 'alice', 'content', NULL, '2024');
                INSERT INTO sessions VALUES ('legacy', 'alice', '2099');
            """)
        with patch.object(database, "DB_PATH", legacy_path):
            database.init_db()
        with closing(sqlite3.connect(legacy_path)) as conn:
            self.assertEqual(conn.execute("SELECT github FROM posts").fetchone()[0], "alice")
            self.assertEqual(conn.execute("SELECT github FROM sessions").fetchone()[0], "alice")
            self.assertIsNotNone(conn.execute("SELECT name FROM sqlite_master WHERE name='local_accounts'").fetchone())


if __name__ == "__main__":
    unittest.main()
