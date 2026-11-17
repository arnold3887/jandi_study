import sqlite3
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException

from attendance import KST
from database import get_conn
from github import github_get
from profiles import public_profile

router = APIRouter(prefix="/api/attendance/graph", tags=["attendance"])


def current_date():
    return datetime.now(KST).date()


@router.get("/{identity}")
async def graph(identity: str, conn: sqlite3.Connection = Depends(get_conn)):
    public_profile(conn, identity)
    end = current_date()
    start = end - timedelta(days=29)
    link = conn.execute(
        "SELECT local_identity, github FROM github_account_links WHERE local_identity=? OR github=?",
        (identity, identity),
    ).fetchone()
    related = (link["local_identity"], link["github"]) if link else (identity, identity)
    manual = {
        row["attendance_date"] for row in conn.execute(
            "SELECT attendance_date FROM manual_attendance WHERE identity IN (?, ?) AND attendance_date BETWEEN ? AND ?",
            (*related, start.isoformat(), end.isoformat()),
        )
    }
    verified = link or conn.execute(
        "SELECT identity FROM verified_github_accounts WHERE identity=?", (identity,)
    ).fetchone()
    github = link["github"] if link else (verified["identity"] if verified else None)
    pushes = set()
    github_status = "not_linked"
    unknown_before = None
    if github:
        github_status = "ok"
        try:
            for page in range(1, 4):
                events = await github_get(f"/users/{github}/events/public", {"per_page": 100, "page": page})
                for event in events:
                    if event["type"] == "PushEvent":
                        date = datetime.fromisoformat(event["created_at"].replace("Z", "+00:00")).astimezone(KST).date()
                        if start <= date <= end:
                            pushes.add(date.isoformat())
                if len(events) < 100:
                    break
                if page == 3:
                    oldest = min(datetime.fromisoformat(e["created_at"].replace("Z", "+00:00")).astimezone(KST).date() for e in events)
                    unknown_before = oldest.isoformat()
                    github_status = "partial"
        except HTTPException:
            github_status = "error"
            pushes.clear()
    days = []
    for offset in range(30):
        date = (start + timedelta(days=offset)).isoformat()
        days.append({
            "date": date,
            "manual": date in manual,
            "github": date in pushes,
            "github_unknown": github_status == "error" or (
                github_status == "partial" and unknown_before is not None and date <= unknown_before
            ),
        })
    return {"start": start.isoformat(), "end": end.isoformat(), "github_status": github_status, "days": days}
