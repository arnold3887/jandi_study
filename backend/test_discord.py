import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient

temp_dir = tempfile.TemporaryDirectory()
os.environ["APP_DB"] = str(Path(temp_dir.name) / "test.db")
os.environ.update({
    "DISCORD_CLIENT_ID": "111",
    "DISCORD_CLIENT_SECRET": "test-secret",
    "DISCORD_BOT_TOKEN": "test-bot-token",
    "DISCORD_GUILD_ID": "222",
    "BASE_URL": "http://testserver",
})

import discord_routes
from auth import create_session
from database import DB_PATH
from main import app

real_async_client = httpx.AsyncClient
POST = {"title": "스터디", "role": "백엔드", "content": "모집", "discord_requested": True}


class DiscordTests(unittest.TestCase):
    def setUp(self):
        if DB_PATH.exists():
            DB_PATH.unlink()
        self.client = TestClient(app)
        self.client.__enter__()
        conn = sqlite3.connect(DB_PATH)
        self.session = create_session(conn, "alice")
        conn.commit()
        conn.close()
        self.client.cookies.set("session", self.session)
        self.channels = []
        self.requests = []
        self.fail_create = False
        self.failure_response = {"code": 50013, "message": "test-sensitive-message"}
        self.timeout_create = False
        self.fail_list = False
        self.member_response = {"roles": ["777"]}
        self.roles_response = [
            {"id": "222", "permissions": str(discord_routes.VIEW)},
            {"id": "777", "permissions": str(discord_routes.MANAGE_CHANNELS | discord_routes.MANAGE_ROLES | discord_routes.SEND)},
        ]
        self.patcher = patch.object(
            discord_routes.httpx, "AsyncClient",
            side_effect=lambda **kwargs: real_async_client(transport=httpx.MockTransport(self.handle), **kwargs),
        )
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.client.__exit__(None, None, None)

    def handle(self, request):
        import json
        self.requests.append((request.method, request.url.path))
        path = request.url.path
        if path == "/api/v10/guilds/222/channels":
            if request.method == "GET":
                if self.fail_list:
                    return httpx.Response(503)
                return httpx.Response(200, json=self.channels)
            if self.fail_create:
                if isinstance(self.failure_response, bytes):
                    return httpx.Response(403, content=self.failure_response)
                return httpx.Response(403, json=self.failure_response)
            data = json.loads(request.content)
            self.channels.append({"id": "333", "topic": data["topic"]})
            self.overwrites = data["permission_overwrites"]
            if self.timeout_create:
                raise httpx.ReadTimeout("timeout", request=request)
            return httpx.Response(201, json={"id": "333"})
        if path == "/api/v10/oauth2/token":
            return httpx.Response(200, json={"access_token": "temporary"})
        if path == "/api/v10/users/@me":
            return httpx.Response(200, json={"id": "444" if request.headers["authorization"].startswith("Bot ") else "555"})
        if path == "/api/v10/guilds/222/members/444":
            return httpx.Response(200, json=self.member_response)
        if path == "/api/v10/guilds/222/roles":
            return httpx.Response(200, json=self.roles_response)
        if path == "/api/v10/guilds/222/members/555":
            return httpx.Response(201, json={})
        if path == "/api/v10/channels/333/permissions/555":
            self.member_permissions = json.loads(request.content)
            return httpx.Response(204)
        return httpx.Response(404)

    def make_post(self):
        response = self.client.post("/api/posts", json=POST)
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def test_create_join_and_delete_retains_channel(self):
        post_id = self.make_post()
        self.assertEqual(self.client.get("/api/posts").json()[0]["discord_status"], "pending")
        response = self.client.post(f"/api/discord/posts/{post_id}/create")
        self.assertEqual(response.json(), {"status": "ready"})
        self.assertEqual(self.overwrites[0]["id"], "222")
        self.assertEqual(int(self.overwrites[0]["deny"]) & discord_routes.VIEW, discord_routes.VIEW)
        self.assertEqual(self.overwrites[1]["id"], "444")
        self.assertEqual(
            int(self.overwrites[1]["allow"]),
            discord_routes.VIEW | discord_routes.SEND | discord_routes.HISTORY | discord_routes.MANAGE_CHANNELS,
        )
        response = self.client.get(f"/api/discord/posts/{post_id}/join", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        query = parse_qs(urlparse(response.headers["location"]).query)
        self.assertEqual(query["scope"], ["identify guilds.join"])
        state = query["state"][0]
        response = self.client.get(f"/api/discord/callback?code=ok&state={state}", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "https://discord.com/channels/222/333")
        self.assertEqual(int(self.member_permissions["allow"]), discord_routes.VIEW | discord_routes.SEND | discord_routes.HISTORY)
        self.assertEqual(self.client.get(f"/api/discord/callback?code=ok&state={state}").status_code, 400)
        self.assertEqual(self.client.delete(f"/api/posts/{post_id}").status_code, 204)
        self.assertEqual(len(self.channels), 1)

    def test_create_failure_and_retry(self):
        post_id = self.make_post()
        self.fail_create = True
        with self.assertLogs("discord_routes", level="WARNING") as logs:
            self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 502)
        self.assertIn("POST HTTP 403 Discord code 50013", logs.output[0])
        self.assertNotIn("test-sensitive-message", logs.output[0])
        self.assertNotIn("test-bot-token", logs.output[0])
        self.assertIn("manage_channels=True", logs.output[-1])
        self.assertIn("manage_roles=True", logs.output[-1])
        self.assertIn("view_channel=True", logs.output[-1])
        self.assertIn("send_messages=True", logs.output[-1])
        self.assertIn("read_message_history=False", logs.output[-1])
        self.assertNotIn("777", "\n".join(logs.output))
        self.assertEqual(self.client.get("/api/posts").json()[0]["discord_status"], "failed")
        self.fail_create = False
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 200)
        self.assertEqual(len(self.channels), 1)

    def test_permission_diagnostics_admin_and_invalid_data(self):
        post_id = self.make_post()
        self.fail_create = True
        self.roles_response[1]["permissions"] = str(discord_routes.ADMINISTRATOR)
        with self.assertLogs("discord_routes", level="WARNING") as logs:
            response = self.client.post(f"/api/discord/posts/{post_id}/create")
        self.assertEqual(response.status_code, 502)
        self.assertIn("administrator=True", logs.output[-1])
        self.assertIn("read_message_history=True", logs.output[-1])
        self.roles_response = [{"id": "222", "permissions": "0"}]
        with self.assertLogs("discord_routes", level="WARNING") as logs:
            response = self.client.post(f"/api/discord/posts/{post_id}/create")
        self.assertEqual(response.status_code, 502)
        self.assertIn("unavailable (invalid API response)", logs.output[-1])
        self.assertEqual(self.client.get("/api/posts").json()[0]["discord_status"], "failed")

    def test_error_logging_handles_invalid_response_without_leaking_content(self):
        post_id = self.make_post()
        self.fail_create = True
        for invalid in (b"secret response", {"code": "secret response"}, [50013], {"code": True}):
            with self.subTest(invalid=invalid):
                self.failure_response = invalid
                with self.assertLogs("discord_routes", level="WARNING") as logs:
                    self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 502)
                self.assertIn("POST HTTP 403 Discord code unavailable", logs.output[0])
                self.assertNotIn("secret response", logs.output[0])

    def test_ambiguous_creation_is_reconciled_without_duplicate(self):
        post_id = self.make_post()
        self.timeout_create = True
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 502)
        self.assertEqual(self.client.get("/api/posts").json()[0]["discord_status"], "uncertain")
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 200)
        self.assertEqual(len(self.channels), 1)

    def test_owner_and_oauth_state_enforced(self):
        post_id = self.make_post()
        conn = sqlite3.connect(DB_PATH)
        bob = create_session(conn, "bob")
        conn.commit()
        conn.close()
        self.client.cookies.set("session", bob)
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 403)
        self.assertEqual(self.client.get("/api/discord/callback?code=ok&state=bad").status_code, 400)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(f"/api/discord/posts/{post_id}/join").status_code, 401)

    def test_uncertain_state_survives_failed_reconciliation(self):
        post_id = self.make_post()
        self.timeout_create = True
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 502)
        self.fail_list = True
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 502)
        self.assertEqual(self.client.get("/api/posts").json()[0]["discord_status"], "uncertain")
        self.fail_list = False
        self.channels.clear()
        self.assertEqual(self.client.post(f"/api/discord/posts/{post_id}/create").status_code, 409)
        self.assertEqual(len([r for r in self.requests if r == ("POST", "/api/v10/guilds/222/channels")]), 1)

    def test_oauth_state_bound_to_github_session(self):
        post_id = self.make_post()
        self.client.post(f"/api/discord/posts/{post_id}/create")
        response = self.client.get(f"/api/discord/posts/{post_id}/join", follow_redirects=False)
        state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
        conn = sqlite3.connect(DB_PATH)
        bob = create_session(conn, "bob")
        conn.commit()
        conn.close()
        self.client.cookies.set("session", bob)
        self.assertEqual(self.client.get(f"/api/discord/callback?code=ok&state={state}").status_code, 400)
        self.client.cookies.set("session", self.session)
        self.assertEqual(self.client.get(f"/api/discord/callback?code=ok&state={state}", follow_redirects=False).status_code, 303)


if __name__ == "__main__":
    unittest.main()
