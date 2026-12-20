"""Group-wide handling. Phrase suggestions never change eligibility."""

import hashlib
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator
from sqlalchemy import and_, select

from app.db.models import HandledPosting, Job, Listing, ResumeVariant, User
from app.jobs.criteria import name_key
from app.jobs.feeds import FEEDS
from app.jobs.schemas import canonical_url
from app.jobs.sources import Board


def built(owner):
    return (
        select(ResumeVariant.id)
        .where(
            ResumeVariant.user_id == owner,
            ResumeVariant.job_id == Job.id,
            ResumeVariant.tailoring_plan_json["kind"].as_string() == "export",
        )
        .correlate(Job)
        .exists()
    )


def external_groups(owner):
    h = HandledPosting
    url = (
        select(Listing.group_id)
        .join(h, h.value == Listing.canonical_url_hash)
        .where(Listing.user_id == owner, h.user_id == owner, h.kind == "url")
    )
    scoped = (
        select(Listing.group_id)
        .join(h, and_(h.board_url == Listing.board_url, h.value == Listing.external_id))
        .where(Listing.user_id == owner, h.user_id == owner, h.kind == "posting_id")
    )
    return url.union_all(scoped)


def excluded_groups(owner):
    scored = (
        select(Listing.group_id)
        .join(Job, Job.canonical_url_hash == Listing.canonical_url_hash)
        .where(Job.user_id == owner, Listing.user_id == owner)
    )
    external = external_groups(owner).subquery()
    return scored.union_all(select(external.c.group_id))


async def suggested_groups(db, owner, groups):
    if not groups:
        return set()
    phrases = (
        await db.execute(
            select(HandledPosting.kind, HandledPosting.value).where(
                HandledPosting.user_id == owner, HandledPosting.kind.in_(["company", "title"])
            )
        )
    ).all()
    if not phrases:
        return set()
    rows = await db.execute(
        select(
            Listing.group_id,
            Listing.posting["company"].as_string(),
            Listing.posting["title"].as_string(),
        ).where(Listing.user_id == owner, Listing.group_id.in_(groups))
    )
    result = set()
    for group, company, title in rows:
        values = {"company": name_key(company), "title": name_key(title)}
        if any(phrase in values[kind] for kind, phrase in phrases):
            result.add(group)
    return result


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["url", "posting_id", "company", "title"]
    value: str = Field(min_length=1, max_length=2048)
    board_url: str | None = Field(None, max_length=2048)

    @model_validator(mode="after")
    def normalize(self):
        if not self.value.isprintable():
            raise ValueError("Use a single line for each value.")
        if self.kind == "posting_id":
            if not self.board_url or len(self.value) > 160:
                raise ValueError("Use a board URL and a posting ID up to 160 characters.")
            if self.board_url not in {feed.url for feed in FEEDS}:
                self.board_url = Board(name="Import", url=self.board_url).url
        elif self.board_url is not None:
            raise ValueError("Only posting IDs take a board URL.")
        elif self.kind == "url":
            url = HttpUrl(self.value)
            if url.username or url.password:
                raise ValueError("Remove credentials from the posting URL.")
            self.value = canonical_url(url)
        else:
            self.value = name_key(self.value)
            if not self.value or len(self.value) > 300:
                raise ValueError("Use a phrase up to 300 characters.")
        return self

    def record(self):
        return dict(
            kind=self.kind,
            board_url=self.board_url,
            label=self.value,
            value=digest(self.value) if self.kind == "url" else self.value,
            identity=digest(self.model_dump_json()),
        )


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[Entry] = Field(min_length=1, max_length=100)
    confirmation: str | None = Field(None, max_length=64)


async def review(db, owner, body):
    records = {row["identity"]: row for row in (entry.record() for entry in body.entries)}
    token = digest(json.dumps([str(owner), sorted(records)]))
    if body.confirmation is not None:
        if body.confirmation != token:
            raise HTTPException(409, "The import changed. Review the records again.")
        await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    existing = set(
        await db.scalars(
            select(HandledPosting.identity).where(
                HandledPosting.user_id == owner, HandledPosting.identity.in_(records)
            )
        )
    )
    pending = [row for key, row in records.items() if key not in existing]
    if body.confirmation is not None:
        db.add_all([HandledPosting(user_id=owner, **row) for row in pending])
        await db.commit()
        return {"added": len(pending)}
    return dict(
        confirmation=token,
        duplicates=len(body.entries) - len(pending),
        entries=[
            dict(kind=row["kind"], board_url=row["board_url"], value=row["label"])
            for row in pending
        ],
    )
