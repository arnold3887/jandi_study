import os
from collections import Counter

import httpx
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Query

load_dotenv()

GITHUB_API = "https://api.github.com"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

router = APIRouter(prefix="/api/github", tags=["github"])


def github_headers() -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "study-team-finder",
    }
    if GITHUB_TOKEN:
        headers["Authorization"] = "Bearer " + GITHUB_TOKEN
    return headers


async def github_get(path: str, params: dict | None = None):
    """GitHub API 호출 + 에러를 사용자 친화적인 HTTP 에러로 변환하는 공통 함수."""
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            res = await client.get(
                f"{GITHUB_API}{path}", headers=github_headers(), params=params
            )
        except httpx.RequestError:
            raise HTTPException(status_code=502, detail="GitHub에 연결할 수 없습니다.")

    if res.status_code == 404:
        raise HTTPException(status_code=404, detail="존재하지 않는 GitHub 아이디입니다.")
    if res.status_code in (403, 429):
        raise HTTPException(status_code=429, detail="GitHub API 호출 한도를 초과했습니다.")
    if res.status_code != 200:
        raise HTTPException(status_code=502, detail="GitHub API 오류가 발생했습니다.")
    return res.json()


@router.get("/{username}/commits")
async def get_recent_commits(username: str, limit: int = Query(5, ge=1, le=10)):
    """최근 Push 이벤트의 최신 커밋을 조회합니다. (검색 API는 사칭 커밋이 섞여 사용 안 함)"""
    events = await github_get(f"/users/{username}/events/public", {"per_page": 30})
    pushes = [e for e in events if e["type"] == "PushEvent"][:limit]

    result = []
    for e in pushes:
        repo = e["repo"]["name"]
        sha = e["payload"]["head"]
        try:
            c = await github_get(f"/repos/{repo}/commits/{sha}")
            message = c["commit"]["message"].split("\n")[0]
        except HTTPException:
            message = "(커밋 내용을 불러올 수 없습니다)"
        result.append(
            {
                "repo": repo,
                "message": message,
                "sha": sha[:7],
                "date": e["created_at"],
                "url": f"https://github.com/{repo}/commit/{sha}",
            }
        )
    return result


@router.get("/{username}/languages")
async def get_language_stats(username: str):
    """본인 레포(포크 제외)의 주 언어를 세어 비율(%)로 돌려줍니다."""
    repos = await github_get(
        f"/users/{username}/repos", {"per_page": 100, "type": "owner"}
    )

    counter = Counter(r["language"] for r in repos if r["language"] and not r["fork"])
    total = sum(counter.values())
    return [
        {"language": lang, "repos": n, "percent": round(n / total * 100, 1)}
        for lang, n in counter.most_common()
    ]


@router.get("/{username}")
async def get_github_profile(username: str):
    """GitHub 아이디로 프로필 정보를 가져와 필요한 값만 돌려줍니다."""
    data = await github_get(f"/users/{username}")
    return {
        "username": data["login"],
        "name": data["name"],
        "avatar_url": data["avatar_url"],
        "bio": data["bio"],
        "public_repos": data["public_repos"],
        "followers": data["followers"],
        "following": data["following"],
        "profile_url": data["html_url"],
        "created_at": data["created_at"],
    }
