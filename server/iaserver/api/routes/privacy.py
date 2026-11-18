"""Privacy endpoint: POST /me/redact (backend.md §9)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from iaserver.api import privacy
from iaserver.api.deps import current_user, get_db

router = APIRouter(tags=["privacy"])


@router.post("/me/redact")
def redact(request: Request, user: dict = Depends(current_user), db=Depends(get_db)) -> dict:
    settings = request.app.state.settings
    result = privacy.redact_current_user(db, user, settings)
    return {"ok": True, **result}
