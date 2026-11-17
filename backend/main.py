import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

import attendance
import attendance_graph
import auth
import discord_routes
import github
import manual_attendance
import posts
import profiles
from database import init_db

load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Study Team Finder API", lifespan=lifespan)


@app.middleware("http")
async def revalidate_frontend(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response


# 화면(frontend)과 API를 같은 주소에서 서빙하므로 CORS 설정이 필요 없어요.
# (쿠키 로그인을 쓰면서 모든 출처를 허용하면 위험해요.)

app.include_router(auth.router)
app.include_router(profiles.router)
app.include_router(discord_routes.router)
app.include_router(github.router)
app.include_router(posts.router)
app.include_router(attendance.router)
app.include_router(attendance_graph.router)
app.include_router(manual_attendance.router)


@app.get("/api/config")
def public_config():
    """프론트에 알려줘도 되는 설정. 카카오 JavaScript 키는 공개용 키예요."""
    return {"kakao_js_key": os.getenv("KAKAO_JS_KEY") or None}


@app.get("/health")
def health_check():
    return {"status": "ok"}


# API 라우트 뒤에 마운트해야 /api 요청이 가려지지 않아요. frontend 폴더만 공개합니다.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
