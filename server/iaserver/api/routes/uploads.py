"""Upload endpoints (backend.md §4, §5.3, §7)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from iaserver.api import repo
from iaserver.api.deps import current_user, get_db, get_store, parse_uuid
from iaserver.core.r2 import R2Store
from iaserver.core.settings import Settings

router = APIRouter(tags=["uploads"])


class UploadCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post("/uploads")
def create_upload(body: UploadCreate, request: Request, user: dict = Depends(current_user),
                  db=Depends(get_db), store: R2Store = Depends(get_store)) -> dict:
    settings: Settings = request.app.state.settings
    return repo.create_upload(db, store, settings, user["user_id"], body.filename, body.size,
                              body.sha256)


@router.post("/uploads/{request_id}/complete")
def complete_upload(request_id: str, user: dict = Depends(current_user), db=Depends(get_db),
                    store: R2Store = Depends(get_store)) -> dict:
    req = repo.request_for_user(db, parse_uuid(request_id, "request_id"), user["user_id"])
    return repo.complete_upload(db, store, req)


@router.get("/uploads/{request_id}")
def get_upload(request_id: str, user: dict = Depends(current_user), db=Depends(get_db)) -> dict:
    req = repo.request_for_user(db, parse_uuid(request_id, "request_id"), user["user_id"])
    return repo.public_upload(req)


@router.get("/me/uploads")
def my_uploads(user: dict = Depends(current_user), db=Depends(get_db), limit: int = 50) -> dict:
    return {"uploads": [repo.public_upload(r) for r in
                        repo.list_requests(db, user["user_id"], limit)]}


@router.delete("/uploads/{request_id}")
def cancel_upload(request_id: str, user: dict = Depends(current_user),
                  db=Depends(get_db)) -> dict:
    req = repo.request_for_user(db, parse_uuid(request_id, "request_id"), user["user_id"])
    return repo.cancel_upload(db, req)
