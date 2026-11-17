import os
import sqlite3
from contextlib import closing
from pathlib import Path

# 테스트 때는 APP_DB 환경변수로 다른 파일을 쓸 수 있어요.
DB_PATH = Path(os.getenv("APP_DB", Path(__file__).parent / "app.db"))


def init_db() -> None:
    """서버가 시작될 때 테이블이 없으면 만들어요."""
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                role TEXT NOT NULL,
                github TEXT NOT NULL,
                content TEXT NOT NULL,
                kakao_url TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS members (
                github TEXT PRIMARY KEY COLLATE NOCASE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                github TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS local_accounts (
                username TEXT PRIMARY KEY COLLATE NOCASE,
                password_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS verified_github_accounts (
                identity TEXT PRIMARY KEY COLLATE NOCASE
            );
            CREATE TABLE IF NOT EXISTS github_account_links (
                local_identity TEXT PRIMARY KEY COLLATE NOCASE,
                github TEXT NOT NULL UNIQUE COLLATE NOCASE
            );
            CREATE TABLE IF NOT EXISTS github_link_states (
                state_hash TEXT PRIMARY KEY,
                session_hash TEXT NOT NULL,
                local_identity TEXT NOT NULL COLLATE NOCASE,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_profiles (
                identity TEXT PRIMARY KEY COLLATE NOCASE,
                nickname TEXT NOT NULL,
                bio TEXT NOT NULL DEFAULT '',
                school TEXT NOT NULL DEFAULT '',
                interests TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT '',
                github_username TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS login_attempts (
                address TEXT NOT NULL,
                attempted_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS manual_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                identity TEXT NOT NULL COLLATE NOCASE,
                attendance_date TEXT NOT NULL,
                content TEXT NOT NULL,
                photo BLOB NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(identity, attendance_date)
            );
            CREATE TABLE IF NOT EXISTS discord_channels (
                post_id INTEGER PRIMARY KEY,
                marker TEXT NOT NULL UNIQUE,
                channel_id TEXT,
                status TEXT NOT NULL,
                error TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS discord_oauth_states (
                state_hash TEXT PRIMARY KEY,
                session_hash TEXT NOT NULL,
                post_id INTEGER NOT NULL,
                expires_at TEXT NOT NULL
            );
            """
        )


def get_conn():
    """요청마다 DB 연결을 열고, 끝나면 닫아주는 FastAPI 의존성."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
