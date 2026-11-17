import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from auth import check_same_origin, require_user
from database import get_conn

router = APIRouter(prefix="/api/profiles", tags=["profiles"])


class ProfileIn(BaseModel):
    nickname: str = Field(min_length=1, max_length=40)
    bio: str = Field(default="", max_length=500)
    school: str = Field(default="", max_length=100)
    interests: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=100)
    github_username: str = Field(default="", max_length=39)

    @field_validator("nickname", "bio", "school", "interests", "role", "github_username")
    @classmethod
    def strip_fields(cls, value: str) -> str:
        return value.strip()

    @field_validator("nickname")
    @classmethod
    def nickname_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("닉네임이 필요합니다.")
        return value

    @field_validator("github_username")
    @classmethod
    def valid_github(cls, value: str) -> str:
        if value and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", value):
            raise ValueError("GitHub 아이디를 확인해 주세요.")
        return value


def public_profile(conn: sqlite3.Connection, identity: str) -> dict:
    row = conn.execute("SELECT * FROM user_profiles WHERE identity = ?", (identity,)).fetchone()
    if row:
        profile = dict(row)
        link = conn.execute("SELECT github FROM github_account_links WHERE local_identity=?", (identity,)).fetchone()
        profile["verified_github"] = link["github"] if link else None
        return profile
    if not identity.startswith("local:") and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", identity):
        return {"identity": identity, "nickname": identity, "bio": "", "school": "",
                "interests": "", "role": "", "github_username": identity, "verified_github": None}
    raise HTTPException(status_code=404, detail="프로필을 찾을 수 없습니다.")


@router.get("/me")
def my_profile(user: str = Depends(require_user), conn: sqlite3.Connection = Depends(get_conn)):
    return public_profile(conn, user)


@router.put("/me")
def update_profile(profile: ProfileIn, request: Request, user: str = Depends(require_user),
                   conn: sqlite3.Connection = Depends(get_conn)):
    check_same_origin(request)
    conn.execute(
        """INSERT INTO user_profiles (identity, nickname, bio, school, interests, role, github_username)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(identity) DO UPDATE SET nickname=excluded.nickname, bio=excluded.bio,
           school=excluded.school, interests=excluded.interests, role=excluded.role,
           github_username=excluded.github_username""",
        (user, profile.nickname, profile.bio, profile.school, profile.interests, profile.role, profile.github_username),
    )
    return public_profile(conn, user)


@router.get("/users/{identity}")
def get_profile(identity: str, conn: sqlite3.Connection = Depends(get_conn)):
    return public_profile(conn, identity)
