import base64
import binascii
import json
import sqlite3
import warnings
from datetime import datetime
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field, ValidationError, field_validator

from attendance import KST
from auth import check_same_origin, require_user
from database import get_conn

router = APIRouter(prefix="/api/attendance/manual", tags=["attendance"])
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 3 * 1024 * 1024
MAX_PIXELS = 16_000_000


class ManualEntry(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    photo: str | None = Field(default=None, max_length=MAX_REQUEST_BYTES)

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("공부한 내용을 입력해 주세요.")
        return value


def today() -> str:
    return datetime.now(KST).date().isoformat()


def normalize_photo(encoded: str) -> bytes:
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="올바른 사진을 선택해 주세요.")
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="사진은 2MB 이하로 올려 주세요.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as image:
                if image.format not in ("JPEG", "PNG"):
                    raise HTTPException(status_code=422, detail="JPEG 또는 PNG 사진만 올릴 수 있어요.")
                if image.width * image.height > MAX_PIXELS:
                    raise HTTPException(status_code=422, detail="사진 해상도는 1600만 화소 이하여야 해요.")
                image = ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((1600, 1600))
                output = BytesIO()
                image.save(output, format="JPEG", quality=85)
                return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(status_code=422, detail="사진을 읽을 수 없어요. 다른 사진을 선택해 주세요.")


@router.get("/today")
def list_today(conn: sqlite3.Connection = Depends(get_conn)):
    date = today()
    rows = conn.execute(
        """SELECT m.id, m.identity, m.content, m.updated_at,
                  COALESCE(p.nickname, m.identity) AS nickname
           FROM manual_attendance m LEFT JOIN user_profiles p ON p.identity = m.identity
           WHERE m.attendance_date = ? ORDER BY m.updated_at DESC, m.id DESC""",
        (date,),
    ).fetchall()
    return {"date": date, "entries": [dict(row) for row in rows]}


@router.get("/{entry_id}/photo")
def get_photo(entry_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute("SELECT photo FROM manual_attendance WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="사진을 찾을 수 없습니다.")
    return Response(content=row["photo"], media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.put("/today")
async def submit_today(request: Request, user: str = Depends(require_user),
                       conn: sqlite3.Connection = Depends(get_conn)):
    check_same_origin(request)
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(status_code=413, detail="요청이 너무 커요. 사진은 2MB 이하로 올려 주세요.")
        chunks.extend(chunk)
    try:
        entry = ManualEntry.model_validate(json.loads(chunks))
    except (ValueError, UnicodeDecodeError, ValidationError):
        raise HTTPException(status_code=422, detail="공부한 내용과 사진을 확인해 주세요.")

    date = today()
    updated = datetime.now(KST).isoformat()
    if entry.photo is None:
        result = conn.execute(
            "UPDATE manual_attendance SET content=?, updated_at=? WHERE identity=? AND attendance_date=?",
            (entry.content, updated, user, date),
        )
        if result.rowcount == 0:
            raise HTTPException(status_code=422, detail="첫 인증에는 사진이 필요해요.")
    else:
        photo = normalize_photo(entry.photo)
        conn.execute(
            """INSERT INTO manual_attendance (identity, attendance_date, content, photo, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(identity, attendance_date) DO UPDATE SET
               content=excluded.content, photo=excluded.photo, updated_at=excluded.updated_at""",
            (user, date, entry.content, photo, updated),
        )
    return {"date": date, "status": "present"}
