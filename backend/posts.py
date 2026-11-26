import sqlite3
import secrets
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from auth import require_user
from database import get_conn

router = APIRouter(prefix="/api/posts", tags=["posts"])

Role = Literal[
    "프론트엔드",
    "백엔드",
    "디자인",
    "기획",
    "데이터/AI",
    "발표자료",
    "자료조사",
    "발표",
    "기타",
]


class PostIn(BaseModel):
    # 작성자(github)는 받지 않아요. 로그인한 사용자로 서버가 정해요.
    title: str = Field(min_length=1, max_length=60)
    role: Role
    content: str = Field(min_length=1, max_length=1000)
    kakao_url: str | None = Field(
        default=None, max_length=300, pattern=r"^https://open\.kakao\.com/\S+$"
    )
    discord_requested: bool = False

    @field_validator("kakao_url", mode="before")
    @classmethod
    def empty_to_none(cls, v):
        return v or None


def get_post_or_404(conn: sqlite3.Connection, post_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="모집글을 찾을 수 없습니다.")
    return row


def check_owner(row: sqlite3.Row, user: str) -> None:
    if row["github"].lower() != user.lower():
        raise HTTPException(status_code=403, detail="내가 쓴 글만 수정/삭제할 수 있습니다.")


@router.get("")
def list_posts(
    role: Role | None = None,
    limit: int = Query(50, ge=1, le=100),
    conn: sqlite3.Connection = Depends(get_conn),
):
    sql = ("SELECT posts.*, discord_channels.status AS discord_status, "
           "COALESCE(user_profiles.nickname, posts.github) AS author_name, "
           "COALESCE(user_profiles.github_username, CASE WHEN posts.github NOT LIKE 'local:%' THEN posts.github ELSE '' END) AS author_github "
           "FROM posts LEFT JOIN discord_channels ON posts.id = discord_channels.post_id "
           "LEFT JOIN user_profiles ON posts.github = user_profiles.identity COLLATE NOCASE")
    params: list = []
    if role:
        sql += " WHERE posts.role = ?"
        params.append(role)
    sql += " ORDER BY posts.id DESC LIMIT ?"
    params.append(limit)
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


@router.post("", status_code=201)
def create_post(
    post: PostIn,
    user: str = Depends(require_user),
    conn: sqlite3.Connection = Depends(get_conn),
):
    cur = conn.execute(
        "INSERT INTO posts (title, role, github, content, kakao_url, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            post.title,
            post.role,
            user,
            post.content,
            post.kakao_url,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    if post.discord_requested:
        conn.execute(
            "INSERT INTO discord_channels (post_id, marker, status, updated_at) VALUES (?, ?, 'pending', ?)",
            (cur.lastrowid, secrets.token_hex(16), datetime.now(timezone.utc).isoformat()),
        )
    return dict(get_post_or_404(conn, cur.lastrowid))


@router.get("/{post_id}")
def read_post(post_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    return dict(get_post_or_404(conn, post_id))


@router.put("/{post_id}")
def update_post(
    post_id: int,
    post: PostIn,
    user: str = Depends(require_user),
    conn: sqlite3.Connection = Depends(get_conn),
):
    check_owner(get_post_or_404(conn, post_id), user)
    conn.execute(
        "UPDATE posts SET title=?, role=?, content=?, kakao_url=? WHERE id=?",
        (post.title, post.role, post.content, post.kakao_url, post_id),
    )
    return dict(get_post_or_404(conn, post_id))


@router.delete("/{post_id}", status_code=204)
def delete_post(
    post_id: int,
    user: str = Depends(require_user),
    conn: sqlite3.Connection = Depends(get_conn),
):
    check_owner(get_post_or_404(conn, post_id), user)
    if conn.execute(
        "SELECT 1 FROM discord_channels WHERE post_id=? AND status='creating'",
        (post_id,),
    ).fetchone():
        raise HTTPException(status_code=409, detail="Discord 채널 생성 중에는 글을 삭제할 수 없습니다.")
    conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    conn.execute("DELETE FROM discord_channels WHERE post_id = ?", (post_id,))
