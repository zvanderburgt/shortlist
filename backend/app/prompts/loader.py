"""Loader and SHA-256 hasher for versioned YAML prompt definitions."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

PROMPTS_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class PromptTemplate:
    """Loaded versioned prompt definition with content hash."""

    task_type: str
    version: str
    prompt_hash: str
    system: str
    user_template: str

    def render_messages(self, **kwargs: Any) -> list[dict[str, str]]:
        """Render system and user chat messages with untrusted inputs isolated in user role."""
        user_content = self.user_template.format(**kwargs)
        return [
            {"role": "system", "content": self.system},
            {"role": "user", "content": user_content},
        ]


@lru_cache(maxsize=64)
def load_prompt(task_type: str, version: str = "v1") -> PromptTemplate:
    """Load and hash `app/prompts/<task_type>/<version>.yaml`."""
    safe_task = Path(task_type).name
    safe_version = Path(version).name
    if safe_task != task_type or safe_version != version:
        raise ValueError("Invalid prompt task_type or version identifier")

    path = PROMPTS_DIR / safe_task / f"{safe_version}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt template not found: {safe_task}/{safe_version}.yaml")

    raw_bytes = path.read_bytes()
    prompt_hash = hashlib.sha256(raw_bytes).hexdigest()
    parsed = yaml.safe_load(raw_bytes.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"Prompt file {path.name} must define a YAML mapping")

    system = str(parsed.get("system", "")).strip()
    user_template = str(parsed.get("user_template", "")).strip()
    if not system or not user_template:
        raise ValueError(
            f"Prompt file {path.name} must define non-empty 'system' and 'user_template'"
        )

    declared_task = str(parsed.get("task_type", task_type))
    declared_version = str(parsed.get("version", version))
    return PromptTemplate(
        task_type=declared_task,
        version=declared_version,
        prompt_hash=prompt_hash,
        system=system,
        user_template=user_template,
    )
