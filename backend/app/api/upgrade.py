"""Fixed commands only; Docker and the checkout stay outside the API."""

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from app.auth.deps import get_current_user
from app.auth.password import check_client

router = APIRouter(prefix="/api/ops", tags=["ops"], dependencies=[Depends(get_current_user)])
SOCKET = "/run/shortlist-upgrade/control.sock"


class UpgradeStatus(BaseModel):
    state: Literal["disabled", "ready", "running", "failed", "updated", "current"]
    revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{4,64}$")


async def exchange(command: bytes):
    async with asyncio.timeout(4):
        reader, writer = await asyncio.open_unix_connection(SOCKET, limit=512)
        try:
            writer.write(command)
            await writer.drain()
            return UpgradeStatus.model_validate_json(await reader.readline())
        finally:
            writer.close()
            await writer.wait_closed()


@router.get("/upgrade")
async def status() -> UpgradeStatus:
    try:
        return await exchange(b"status\n")
    except (FileNotFoundError, ConnectionRefusedError):
        return UpgradeStatus(state="disabled")
    except (OSError, TimeoutError, ValueError, ValidationError) as exc:
        raise HTTPException(503, "Cannot reach the host updater.") from exc


@router.post("/upgrade", status_code=202)
async def upgrade(request: Request, confirm: Literal["main"]) -> UpgradeStatus:
    check_client(request)
    try:
        result = await exchange(b"upgrade\n")
    except (OSError, TimeoutError, ValueError, ValidationError) as exc:
        raise HTTPException(503, "Cannot reach the host updater. Check its status.") from exc
    if result.state != "running":
        raise HTTPException(409, "Check the host updater logs before retrying.")
    return result
