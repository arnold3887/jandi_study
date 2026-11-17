import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import require_user
from database import get_conn
from github import github_get

router = APIRouter(prefix="/api", tags=["attendance"])

# 한국 날짜 기준으로 "오늘"을 계산해요.
KST = timezone(timedelta(hours=9))


class MemberIn(BaseModel):
    github: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")


@router.get("/members")
def list_members(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute("SELECT github, created_at FROM members ORDER BY created_at").fetchall()
    return [dict(r) for r in rows]


@router.post("/members", status_code=201, dependencies=[Depends(require_user)])
async def add_member(member: MemberIn, conn: sqlite3.Connection = Depends(get_conn)):
    # 실제로 존재하는 GitHub 아이디만 등록해요.
    profile = await github_get(f"/users/{member.github}")
    login = profile["login"]
    try:
        conn.execute(
            "INSERT INTO members (github, created_at) VALUES (?, ?)",
            (login, datetime.now(timezone.utc).isoformat()),
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="이미 등록된 팀원입니다.")
    return {"github": login}


@router.delete("/members/{github}", status_code=204, dependencies=[Depends(require_user)])
def remove_member(github: str, conn: sqlite3.Connection = Depends(get_conn)):
    cur = conn.execute("DELETE FROM members WHERE github = ?", (github,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="등록되지 않은 팀원입니다.")


async def check_one(github: str, today) -> dict:
    """한 명의 오늘 Push 여부를 확인해요. 실패해도 다른 팀원 결과는 살려요."""
    try:
        events = await github_get(f"/users/{github}/events/public", {"per_page": 100})
    except HTTPException as e:
        return {"github": github, "error": e.detail}

    pushes = [
        (datetime.fromisoformat(e["created_at"].replace("Z", "+00:00")), e["repo"]["name"])
        for e in events
        if e["type"] == "PushEvent"
    ]
    today_pushes = [p for p in pushes if p[0].astimezone(KST).date() == today]
    last = max(pushes, default=None)
    return {
        "github": github,
        "present": bool(today_pushes),
        "push_count": len(today_pushes),
        "last_push_at": last[0].isoformat() if last else None,
        "last_repo": last[1] if last else None,
    }


@router.get("/attendance/today")
async def attendance_today(conn: sqlite3.Connection = Depends(get_conn)):
    members = [r["github"] for r in conn.execute("SELECT github FROM members").fetchall()]
    today = datetime.now(KST).date()
    results = await asyncio.gather(*(check_one(m, today) for m in members))
    for result in results:
        manual = conn.execute(
            """SELECT 1 FROM manual_attendance m
               LEFT JOIN github_account_links l ON l.local_identity = m.identity
               WHERE m.attendance_date=? AND (m.identity = ? COLLATE NOCASE OR l.github = ? COLLATE NOCASE)
               LIMIT 1""",
            (today.isoformat(), result["github"], result["github"]),
        ).fetchone() is not None
        result["manual_present"] = manual
        result["github_present"] = result.get("present")
        result["present"] = True if manual else result.get("present")
    return {"date": today.isoformat(), "members": results}
