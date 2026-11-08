import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException
from fastapi.responses import RedirectResponse, Response

from database import get_conn

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "session"
STATE_COOKIE = "oauth_state"
NEXT_COOKIE = "oauth_next"
SESSION_DAYS = 7
# 로그인 후 돌아갈 수 있는 페이지는 우리 사이트 화면으로만 제한해요.
ALLOWED_NEXT = {"index.html", "profile.html", "board.html", "attendance.html"}


def settings() -> tuple[str, str, str]:
    return (
        os.getenv("GITHUB_CLIENT_ID", ""),
        os.getenv("GITHUB_CLIENT_SECRET", ""),
        os.getenv("BASE_URL", "http://localhost:8000").rstrip("/"),
    )


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_options() -> dict:
    # JS에서 읽을 수 없고(HttpOnly), 다른 사이트에서 온 요청엔 실리지 않는(Lax) 쿠키
    _, _, base = settings()
    return {"httponly": True, "samesite": "lax", "secure": base.startswith("https")}


async def exchange_code(code: str) -> str:
    """GitHub가 준 code를 GitHub 아이디(login)로 바꿔요. 액세스 토큰은 저장하지 않아요."""
    client_id, client_secret, base = settings()
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            token_res = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": f"{base}/api/auth/callback",
                },
            )
            access_token = token_res.json().get("access_token")
            if not access_token:
                raise HTTPException(status_code=400, detail="GitHub 로그인에 실패했습니다.")
            user_res = await client.get(
                "https://api.github.com/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": "Bearer " + access_token,
                    "User-Agent": "study-team-finder",
                },
            )
            if user_res.status_code != 200:
                raise HTTPException(status_code=400, detail="GitHub 사용자 정보를 가져오지 못했습니다.")
            return user_res.json()["login"]
        except (httpx.RequestError, ValueError):
            raise HTTPException(status_code=502, detail="GitHub에 연결할 수 없습니다.")


def create_session(conn: sqlite3.Connection, github: str) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (datetime.now(timezone.utc).isoformat(),))
    conn.execute(
        "INSERT INTO sessions (token_hash, github, expires_at) VALUES (?, ?, ?)",
        (hash_token(token), github, expires.isoformat()),
    )
    return token


def current_user(
    session: str | None = Cookie(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> str | None:
    """로그인한 GitHub 아이디를 돌려줘요. 로그인 안 했으면 None."""
    if not session:
        return None
    row = conn.execute(
        "SELECT github, expires_at FROM sessions WHERE token_hash = ?", (hash_token(session),)
    ).fetchone()
    if row is None or row["expires_at"] < datetime.now(timezone.utc).isoformat():
        return None
    return row["github"]


def require_user(user: str | None = Depends(current_user)) -> str:
    if user is None:
        raise HTTPException(status_code=401, detail="GitHub 로그인이 필요합니다.")
    return user


@router.get("/login")
def login(next: str = "board.html"):
    client_id, _, base = settings()
    if not client_id:
        raise HTTPException(status_code=503, detail="서버에 GitHub 로그인 설정(GITHUB_CLIENT_ID)이 없습니다.")
    state = secrets.token_urlsafe(24)
    query = urlencode(
        {"client_id": client_id, "redirect_uri": f"{base}/api/auth/callback", "state": state}
    )
    res = RedirectResponse(f"https://github.com/login/oauth/authorize?{query}")
    res.set_cookie(STATE_COOKIE, state, max_age=600, **cookie_options())
    res.set_cookie(NEXT_COOKIE, next if next in ALLOWED_NEXT else "board.html", max_age=600, **cookie_options())
    return res


@router.get("/callback")
async def callback(
    code: str = "",
    state: str = "",
    oauth_state: str | None = Cookie(default=None),
    oauth_next: str | None = Cookie(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
):
    # state가 내가 보낸 값과 같아야 해요. (다른 사람이 만든 로그인 링크를 눌러 속는 공격 방지)
    if not code or not oauth_state or not secrets.compare_digest(state, oauth_state):
        raise HTTPException(status_code=400, detail="잘못된 로그인 요청입니다. 다시 시도해 주세요.")

    github = await exchange_code(code)
    token = create_session(conn, github)

    next_page = oauth_next if oauth_next in ALLOWED_NEXT else "board.html"
    res = RedirectResponse(f"/{next_page}")
    res.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, **cookie_options())
    res.delete_cookie(STATE_COOKIE)
    res.delete_cookie(NEXT_COOKIE)
    return res


@router.get("/me")
def me(user: str | None = Depends(current_user)):
    return {"login": user}


@router.post("/logout", status_code=204)
def logout(session: str | None = Cookie(default=None), conn: sqlite3.Connection = Depends(get_conn)):
    if session:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(session),))
    res = Response(status_code=204)
    res.delete_cookie(SESSION_COOKIE)
    return res
