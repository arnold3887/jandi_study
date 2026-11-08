import logging
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from auth import hash_token, require_user, settings
from database import get_conn
from posts import check_owner, get_post_or_404

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/discord", tags=["discord"])
API = "https://discord.com/api/v10"
VIEW = 1 << 10
SEND = 1 << 11
HISTORY = 1 << 16
MANAGE_CHANNELS = 1 << 4
MANAGE_ROLES = 1 << 28
ADMINISTRATOR = 1 << 3


def now() -> datetime:
    return datetime.now(timezone.utc)


def config() -> tuple[str, str, str, str, str]:
    client_id = os.getenv("DISCORD_CLIENT_ID", "").strip()
    secret = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
    bot = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    guild = os.getenv("DISCORD_GUILD_ID", "").strip()
    base = settings()[2]
    if not client_id or not secret or not bot or not guild.isascii() or not guild.isdigit():
        raise HTTPException(503, "Discord 서버 설정이 없습니다. 관리자에게 문의해 주세요.")
    return client_id, secret, bot, guild, base


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings()[2]:
        raise HTTPException(403, "허용되지 않은 요청 출처입니다.")


async def discord_request(client: httpx.AsyncClient, method: str, path: str, bot: str, **kwargs) -> httpx.Response:
    try:
        response = await client.request(method, API + path, headers={"Authorization": f"Bot {bot}"}, **kwargs)
    except httpx.RequestError as exc:
        logger.warning("Discord request failed: %s (%s)", method, type(exc).__name__)
        raise HTTPException(502, "Discord에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.") from exc
    if not response.is_success:
        try:
            body = response.json()
        except ValueError:
            body = None
        code = body.get("code") if isinstance(body, dict) else None
        if type(code) is int and 0 <= code <= 999999999:
            logger.warning("Discord API request failed: %s HTTP %s Discord code %s", method, response.status_code, code)
        else:
            logger.warning("Discord API request failed: %s HTTP %s Discord code unavailable", method, response.status_code)
    return response


async def log_bot_guild_permissions(
    client: httpx.AsyncClient, bot: str, guild: str, bot_id: str
) -> None:
    try:
        member = await discord_request(client, "GET", f"/guilds/{guild}/members/{bot_id}", bot)
        roles = await discord_request(client, "GET", f"/guilds/{guild}/roles", bot)
    except HTTPException:
        logger.warning("Discord bot guild permissions: unavailable (request failed)")
        return
    if member.status_code != 200 or roles.status_code != 200:
        logger.warning("Discord bot guild permissions: unavailable (API error)")
        return
    try:
        member_data = member.json()
        role_data = roles.json()
        if not isinstance(member_data, dict) or not isinstance(member_data.get("roles"), list):
            raise ValueError("Invalid member roles")
        role_ids = member_data["roles"]
        if not all(isinstance(role_id, str) for role_id in role_ids) or not isinstance(role_data, list):
            raise ValueError("Invalid role data")
        required_ids = set(role_ids) | {guild}
        permissions = 0
        found_ids = set()
        for role in role_data:
            if not isinstance(role, dict) or not isinstance(role.get("id"), str):
                raise ValueError("Invalid role")
            if role["id"] in required_ids:
                bits = role.get("permissions")
                if not isinstance(bits, str) or not bits.isascii() or not bits.isdigit():
                    raise ValueError("Invalid permissions")
                permissions |= int(bits)
                found_ids.add(role["id"])
        if found_ids != required_ids:
            raise ValueError("Missing role")
    except (ValueError, TypeError):
        logger.warning("Discord bot guild permissions: unavailable (invalid API response)")
        return
    admin = bool(permissions & ADMINISTRATOR)
    def enabled(bit: int) -> bool:
        return admin or bool(permissions & bit)

    logger.warning(
        "Discord bot guild permissions: administrator=%s manage_channels=%s manage_roles=%s "
        "view_channel=%s send_messages=%s read_message_history=%s",
        admin, enabled(MANAGE_CHANNELS), enabled(MANAGE_ROLES),
        enabled(VIEW), enabled(SEND), enabled(HISTORY),
    )


@router.post("/posts/{post_id}/create")
async def create_channel(
    post_id: int,
    request: Request,
    user: str = Depends(require_user),
    conn: sqlite3.Connection = Depends(get_conn),
):
    check_origin(request)
    check_owner(get_post_or_404(conn, post_id), user)
    row = conn.execute("SELECT * FROM discord_channels WHERE post_id=?", (post_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Discord 채널을 신청한 모집글이 아닙니다.")
    if row["status"] == "ready":
        return {"status": "ready"}
    stale_before = (now() - timedelta(minutes=2)).isoformat()
    claim = conn.execute(
        "UPDATE discord_channels SET status='creating', updated_at=? WHERE post_id=? "
        "AND (status IN ('pending', 'failed', 'uncertain') OR (status='creating' AND updated_at < ?))",
        (now().isoformat(), post_id, stale_before),
    )
    if claim.rowcount != 1:
        raise HTTPException(409, "이미 Discord 채널 생성이 진행 중입니다.")
    previous_status = row["status"]
    marker = row["marker"]
    conn.commit()
    status = "uncertain" if previous_status in ("uncertain", "creating") else "failed"
    try:
        _, _, bot, guild, _ = config()
        async with httpx.AsyncClient(timeout=15) as client:
            response = await discord_request(client, "GET", f"/guilds/{guild}/channels", bot)
            if response.status_code != 200:
                raise HTTPException(502, "Discord 채널 목록을 확인할 수 없습니다. 봇 권한을 확인해 주세요.")
            matches = [c for c in response.json() if c.get("topic") == f"jandistudy:{marker}"]
            if len(matches) > 1:
                status = "uncertain"
                raise HTTPException(409, "동일한 채널이 여러 개 발견됐습니다. 서버 관리자에게 확인을 요청해 주세요.")
            if matches:
                channel_id = matches[0]["id"]
            else:
                if previous_status in ("uncertain", "creating"):
                    status = "uncertain"
                    raise HTTPException(409, "이전 생성 결과가 불확실합니다. Discord 서버에서 채널을 확인해 주세요.")
                me = await discord_request(client, "GET", "/users/@me", bot)
                if me.status_code != 200:
                    raise HTTPException(502, "Discord 봇 정보를 확인할 수 없습니다.")
                bot_id = me.json()["id"]
                payload = {
                    "name": f"study-{marker[:12]}",
                    "type": 0,
                    "topic": f"jandistudy:{marker}",
                    "permission_overwrites": [
                        {"id": guild, "type": 0, "deny": str(VIEW), "allow": "0"},
                        {"id": bot_id, "type": 1,
                         "allow": str(VIEW | SEND | HISTORY | MANAGE_CHANNELS), "deny": "0"},
                    ],
                }
                status = "uncertain"
                response = await discord_request(client, "POST", f"/guilds/{guild}/channels", bot, json=payload)
                if response.status_code not in (200, 201):
                    if 400 <= response.status_code < 500:
                        status = "failed"
                    if response.status_code == 403:
                        await log_bot_guild_permissions(client, bot, guild, bot_id)
                    raise HTTPException(502, "Discord 채널 생성에 실패했습니다. 봇 권한과 서버 설정을 확인해 주세요.")
                channel_id = response.json()["id"]
            conn.execute(
                "UPDATE discord_channels SET channel_id=?, status='ready', error=NULL, updated_at=? WHERE post_id=?",
                (channel_id, now().isoformat(), post_id),
            )
            conn.commit()
            return {"status": "ready"}
    except HTTPException as exc:
        conn.execute(
            "UPDATE discord_channels SET status=?, error=?, updated_at=? WHERE post_id=?",
            (status, str(exc.detail), now().isoformat(), post_id),
        )
        conn.commit()
        raise


@router.get("/posts/{post_id}/join")
def start_join(
    post_id: int,
    session: str | None = Cookie(default=None),
    user: str = Depends(require_user),
    conn: sqlite3.Connection = Depends(get_conn),
):
    get_post_or_404(conn, post_id)
    row = conn.execute("SELECT status FROM discord_channels WHERE post_id=?", (post_id,)).fetchone()
    if row is None or row["status"] != "ready":
        raise HTTPException(409, "Discord 채널이 아직 준비되지 않았습니다.")
    client_id, _, _, _, base = config()
    if not session:
        raise HTTPException(401, "GitHub 로그인이 필요합니다.")
    state = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM discord_oauth_states WHERE expires_at < ?", (now().isoformat(),))
    conn.execute(
        "INSERT INTO discord_oauth_states VALUES (?, ?, ?, ?)",
        (hash_token(state), hash_token(session), post_id, (now() + timedelta(minutes=10)).isoformat()),
    )
    conn.commit()
    query = urlencode({
        "client_id": client_id, "redirect_uri": f"{base}/api/discord/callback",
        "response_type": "code", "scope": "identify guilds.join", "state": state,
    })
    return RedirectResponse("https://discord.com/oauth2/authorize?" + query)


@router.get("/callback")
async def finish_join(
    state: str = "",
    code: str = "",
    error: str = "",
    session: str | None = Cookie(default=None),
    user: str = Depends(require_user),
    conn: sqlite3.Connection = Depends(get_conn),
):
    if not state or not session:
        raise HTTPException(400, "Discord 인증 요청이 유효하지 않습니다.")
    state_row = conn.execute(
        "SELECT * FROM discord_oauth_states WHERE state_hash=?", (hash_token(state),)
    ).fetchone()
    if (state_row is None or state_row["session_hash"] != hash_token(session)
            or state_row["expires_at"] < now().isoformat()):
        raise HTTPException(400, "Discord 인증 요청이 만료되었거나 유효하지 않습니다.")
    consumed = conn.execute("DELETE FROM discord_oauth_states WHERE state_hash=?", (hash_token(state),))
    conn.commit()
    if consumed.rowcount != 1:
        raise HTTPException(400, "이미 사용한 Discord 인증 요청입니다.")
    if error or not code:
        raise HTTPException(400, "Discord 인증이 취소되었거나 실패했습니다. 게시판에서 다시 시도해 주세요.")
    post_id = state_row["post_id"]
    get_post_or_404(conn, post_id)
    row = conn.execute("SELECT * FROM discord_channels WHERE post_id=?", (post_id,)).fetchone()
    if row is None or row["status"] != "ready":
        raise HTTPException(409, "Discord 채널을 찾을 수 없습니다.")
    client_id, secret, bot, guild, base = config()
    async with httpx.AsyncClient(timeout=15) as client:
        try:
            token_response = await client.post(f"{API}/oauth2/token", data={
                "client_id": client_id, "client_secret": secret, "grant_type": "authorization_code",
                "code": code, "redirect_uri": f"{base}/api/discord/callback",
            })
            if token_response.status_code != 200:
                raise HTTPException(502, "Discord 인증에 실패했습니다. 앱 설정을 확인해 주세요.")
            token = token_response.json()["access_token"]
            identity = await client.get(f"{API}/users/@me", headers={"Authorization": f"Bearer {token}"})
            if identity.status_code != 200:
                raise HTTPException(502, "Discord 계정을 확인할 수 없습니다.")
            discord_id = identity.json()["id"]
        except httpx.RequestError as exc:
            logger.warning("Discord OAuth request failed: %s", type(exc).__name__)
            raise HTTPException(502, "Discord 인증 서버에 연결할 수 없습니다.") from exc
        member = await discord_request(
            client, "PUT", f"/guilds/{guild}/members/{discord_id}", bot, json={"access_token": token}
        )
        if member.status_code not in (201, 204):
            raise HTTPException(502, "Discord 서버에 참가하지 못했습니다. 서버 설정과 봇 권한을 확인해 주세요.")
        channel_id = row["channel_id"]
        permission = await discord_request(
            client, "PUT", f"/channels/{channel_id}/permissions/{discord_id}", bot,
            json={"type": 1, "allow": str(VIEW | SEND | HISTORY), "deny": "0"},
        )
        if permission.status_code != 204:
            raise HTTPException(502, "Discord 채널 접근 권한을 부여하지 못했습니다. 봇 권한을 확인해 주세요.")
    return RedirectResponse(f"https://discord.com/channels/{guild}/{channel_id}", status_code=303)
