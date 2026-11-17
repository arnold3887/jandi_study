import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from database import get_conn

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "session"
STATE_COOKIE = "oauth_state"
LINK_STATE_COOKIE = "github_link_state"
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
    """로그인한 사용자 식별자를 돌려줘요. 로그인 안 했으면 None."""
    if not session:
        return None
    row = conn.execute(
        "SELECT github, expires_at FROM sessions WHERE token_hash = ?", (hash_token(session),)
    ).fetchone()
    if row is None or row["expires_at"] < datetime.now(timezone.utc).isoformat():
        return None
    if not row["github"].startswith("local:"):
        conn.execute("INSERT OR IGNORE INTO verified_github_accounts (identity) VALUES (?)", (row["github"],))
    return row["github"]


def require_user(user: str | None = Depends(current_user)) -> str:
    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")
    return user


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=10, max_length=128)


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)


def check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings()[2]:
        raise HTTPException(status_code=403, detail="허용되지 않은 요청 출처입니다.")


def limit_attempts(conn: sqlite3.Connection, request: Request) -> None:
    address = request.client.host if request.client else "unknown"
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("DELETE FROM login_attempts WHERE attempted_at < ?", (cutoff,))
    count = conn.execute("SELECT COUNT(*) FROM login_attempts WHERE address = ?", (address,)).fetchone()[0]
    if count >= 10:
        conn.commit()
        raise HTTPException(status_code=429, detail="요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.")
    conn.execute("INSERT INTO login_attempts VALUES (?, ?)", (address, datetime.now(timezone.utc).isoformat()))
    conn.commit()


def set_session(response: Response, conn: sqlite3.Connection, identity: str) -> None:
    token = create_session(conn, identity)
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, **cookie_options())


@router.post("/register", status_code=201)
def register(credentials: Credentials, request: Request, response: Response, conn: sqlite3.Connection = Depends(get_conn)):
    check_same_origin(request)
    limit_attempts(conn, request)
    username = credentials.username.lower()
    salt = secrets.token_bytes(16)
    password_hash = salt.hex() + ":" + password_digest(credentials.password, salt).hex()
    try:
        conn.execute("INSERT INTO local_accounts VALUES (?, ?)", (username, password_hash))
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="이미 사용 중인 아이디입니다.")
    identity = "local:" + username
    conn.execute("INSERT INTO user_profiles (identity, nickname) VALUES (?, ?)", (identity, username))
    set_session(response, conn, identity)
    return {"login": identity}


@router.post("/password-login")
def password_login(credentials: Credentials, request: Request, response: Response, conn: sqlite3.Connection = Depends(get_conn)):
    check_same_origin(request)
    limit_attempts(conn, request)
    row = conn.execute("SELECT username, password_hash FROM local_accounts WHERE username = ?", (credentials.username,)).fetchone()
    stored = row["password_hash"] if row else "00" * 16 + ":" + "00" * 64
    salt_hex, digest_hex = stored.split(":", 1)
    matches = secrets.compare_digest(password_digest(credentials.password, bytes.fromhex(salt_hex)), bytes.fromhex(digest_hex))
    if row is None or not matches:
        raise HTTPException(status_code=401, detail="아이디 또는 비밀번호가 올바르지 않습니다.")
    identity = "local:" + row["username"]
    set_session(response, conn, identity)
    return {"login": identity}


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


@router.post("/github-link")
def start_github_link(request: Request, response: Response, session: str | None = Cookie(default=None),
                      user: str = Depends(require_user), conn: sqlite3.Connection = Depends(get_conn)):
    check_same_origin(request)
    if not user.startswith("local:") or not session:
        raise HTTPException(status_code=400, detail="아이디로 로그인한 계정에서 연결해 주세요.")
    if conn.execute("SELECT 1 FROM github_account_links WHERE local_identity=?", (user,)).fetchone():
        raise HTTPException(status_code=409, detail="이미 GitHub 계정이 연결되어 있습니다.")
    client_id, _, base = settings()
    if not client_id:
        raise HTTPException(status_code=503, detail="서버에 GitHub 로그인 설정이 없습니다.")
    state = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    conn.execute("DELETE FROM github_link_states WHERE expires_at < ?", (datetime.now(timezone.utc).isoformat(),))
    conn.execute("INSERT INTO github_link_states VALUES (?, ?, ?, ?)",
                 (hash_token(state), hash_token(session), user, expires.isoformat()))
    response.set_cookie(LINK_STATE_COOKIE, state, max_age=600, **cookie_options())
    return {"url": "https://github.com/login/oauth/authorize?" + urlencode({
        "client_id": client_id, "redirect_uri": f"{base}/api/auth/callback", "state": state,
    })}


@router.get("/callback")
async def callback(
    code: str = "",
    state: str = "",
    oauth_state: str | None = Cookie(default=None),
    oauth_next: str | None = Cookie(default=None),
    github_link_state: str | None = Cookie(default=None),
    session: str | None = Cookie(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
):
    if state and github_link_state and secrets.compare_digest(state, github_link_state):
        state_hash = hash_token(state)
        link = conn.execute("SELECT * FROM github_link_states WHERE state_hash=?", (state_hash,)).fetchone()
        if (not code or not link or not session or
                not secrets.compare_digest(link["session_hash"], hash_token(session)) or
                link["expires_at"] < datetime.now(timezone.utc).isoformat()):
            raise HTTPException(status_code=400, detail="연결 요청이 만료되었거나 로그인 세션이 변경됐습니다.")
        active = conn.execute("SELECT github, expires_at FROM sessions WHERE token_hash=?", (hash_token(session),)).fetchone()
        if not active or active["expires_at"] < datetime.now(timezone.utc).isoformat() or active["github"] != link["local_identity"]:
            raise HTTPException(status_code=400, detail="연결을 시작한 계정으로 다시 로그인해 주세요.")
        conn.execute("DELETE FROM github_link_states WHERE state_hash=?", (state_hash,))
        conn.commit()
        github = await exchange_code(code)
        try:
            conn.execute("INSERT INTO github_account_links VALUES (?, ?)", (link["local_identity"], github))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="이미 연결된 계정입니다. 다른 GitHub 또는 사이트 계정을 확인해 주세요.")
        res = RedirectResponse("/profile.html?linked=1", status_code=303)
        res.delete_cookie(LINK_STATE_COOKIE)
        return res
    # state가 내가 보낸 값과 같아야 해요. (다른 사람이 만든 로그인 링크를 눌러 속는 공격 방지)
    if not code or not oauth_state or not secrets.compare_digest(state, oauth_state):
        raise HTTPException(status_code=400, detail="잘못된 로그인 요청입니다. 다시 시도해 주세요.")

    github = await exchange_code(code)
    conn.execute("INSERT OR IGNORE INTO verified_github_accounts (identity) VALUES (?)", (github,))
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
def logout(request: Request, session: str | None = Cookie(default=None), conn: sqlite3.Connection = Depends(get_conn)):
    check_same_origin(request)
    if session:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(session),))
    res = Response(status_code=204)
    res.delete_cookie(SESSION_COOKIE)
    return res
