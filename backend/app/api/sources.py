"""Per-user discovery preferences. Only parse known public board links locally."""

import json
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import User
from app.db.session import get_db

router = APIRouter(prefix="/api/sources", tags=["sources"])
Source = Literal["Greenhouse", "Lever", "Ashby", "We Work Remotely", "Remotive"]
HOSTS = {
    "job-boards.greenhouse.io": "Greenhouse",
    "jobs.lever.co": "Lever",
    "jobs.ashbyhq.com": "Ashby",
}


class Board(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=2048)

    @field_validator("url")
    @classmethod
    def board_root(cls, value: str) -> str:
        parts = urlsplit(value)
        host = parts.netloc.lower()
        if host == "boards.greenhouse.io":
            host = "job-boards.greenhouse.io"
        slug = parts.path.split("/")[1] if parts.path.startswith("/") else ""
        if (
            parts.scheme != "https"
            or host not in HOSTS
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", slug)
        ):
            raise ValueError("Use a public HTTPS board from Greenhouse, Lever or Ashby.")
        return f"https://{host}/{slug}"


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=0, ge=0)
    disabled: list[Source] = Field(default_factory=list, max_length=5)
    followed: list[Board] = Field(default_factory=list, max_length=500)
    followed_only: bool = False

    @model_validator(mode="after")
    def unique_boards(self):
        if len({b.url for b in self.followed}) != len(self.followed):
            raise ValueError("You already follow this board.")
        return self


class Sources(BaseModel):
    preferences: Preferences
    catalog: list[Board]
    hosts: dict[str, Source]


catalog_path = Path(__file__).resolve().parents[1] / "jobs" / "employers.json"
CATALOG = [
    Board.model_validate(row) for row in json.loads(catalog_path.read_text(encoding="utf-8"))
]


def view(user: User) -> Sources:
    return Sources(
        preferences=Preferences.model_validate(user.discovery_preferences or {}),
        catalog=CATALOG,
        hosts=HOSTS,
    )


@router.get("")
async def sources(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Sources:
    owner = (
        await db.scalars(
            select(User).where(User.id == user.id).execution_options(populate_existing=True)
        )
    ).one()
    return view(owner)


@router.put("")
async def save_sources(
    body: Preferences, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Sources:
    owner = (
        await db.scalars(
            select(User)
            .where(User.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()
    current = Preferences.model_validate(owner.discovery_preferences or {})
    if current.version != body.version:
        raise HTTPException(409, "Source settings changed. Reopen Sources and try again.")
    owner.discovery_preferences = body.model_copy(
        update={"version": current.version + 1}
    ).model_dump()
    result = view(owner)
    await db.commit()
    return result
