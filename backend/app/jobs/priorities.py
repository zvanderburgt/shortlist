"""Read-time discovery ordering, independent of eligibility and paid review caches."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Float, case, cast, func, null, or_, select

from app.db.models import Listing, User

Factor = Literal["fit", "role", "remote", "location", "pay", "growth"]
Weight = Annotated[int, Field(strict=True, ge=0, le=100)]
PRESETS = {
    "balanced": dict(fit=50, role=20, remote=5, location=10, pay=10, growth=5),
    "qualified": dict(fit=85, role=10, remote=0, location=5, pay=0, growth=0),
    "remote": dict(fit=30, role=10, remote=50, location=5, pay=5, growth=0),
    "pay": dict(fit=30, role=10, remote=5, location=5, pay=50, growth=0),
    "growth": dict(fit=35, role=5, remote=5, location=5, pay=5, growth=45),
}


class Priorities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset: Literal["legacy", "balanced", "qualified", "remote", "pay", "growth", "custom"]
    weights: dict[Factor, Weight] | None = None

    @model_validator(mode="after")
    def check_weights(self):
        if self.preset == "custom":
            if not self.weights or not sum(self.weights.values()):
                raise ValueError("Choose at least one positive weight.")
        elif self.weights is not None:
            raise ValueError("Only custom priorities accept weights.")
        return self

    def active_weights(self):
        return self.weights or PRESETS.get(self.preset, PRESETS["balanced"])


async def settings(db, owner):
    raw = await db.scalar(select(User.ranking_priorities).where(User.id == owner))
    return Priorities.model_validate(raw or {"preset": "legacy"})


def measures(config: Priorities):
    """Use the same SQL values for labels, ordering before pagination and digest selection."""
    detail = Listing.fit_detail
    stored = detail["factors"]
    weights = config.active_weights()
    # Old rows have no factor snapshot. Keep their known role points and advertised mode.
    mode = Listing.posting["work_mode"].as_string()
    factors = {
        "role": case(
            (
                detail["factors"].as_string().is_(None),
                detail["points"]["role"].as_float() * (100 / 45),
            ),
            else_=stored["role"].as_float(),
        ),
        "remote": func.coalesce(
            stored["remote"].as_float(),
            case((mode == "remote", 100), (mode.in_(["hybrid", "onsite"]), 0)),
        ),
        **{key: stored[key].as_float() for key in ("location", "pay", "growth")},
    }
    preferences = {k: v for k, v in factors.items() if weights.get(k)}
    total = sum(weights[k] for k in preferences)
    points = sum(func.coalesce(v, 50) * weights[k] for k, v in preferences.items())
    eligible = Listing.fit >= 0
    desirability = (
        case(
            (
                eligible & or_(*(v.is_not(None) for v in preferences.values())),
                points / float(total),
            )
        )
        if total
        else cast(null(), Float)
    )

    # Preserve the native basis (estimate, verified coverage or tier). Provisional
    # fit may already contain a dismissal penalty; start from unpenalized rules.
    fit = func.coalesce(
        detail["assessment"]["qualification"].as_float(),
        case((detail["mode"].as_string() == "provisional", detail["rules"].as_float())),
        Listing.fit,
    )
    base = (points + fit * weights.get("fit", 0)) / float(sum(weights.values()))
    adjusted = base - case((detail["lowered_for"].as_string().is_not(None), 10), else_=0)
    if not weights.get("fit"):
        eligible = eligible & desirability.is_not(None)
    priority = case((eligible, case((adjusted < 0, 0), else_=adjusted)))
    return priority, desirability
