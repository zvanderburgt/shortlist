"""Deterministic local PII scrubber and local-only contact header extractor."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

PLACEHOLDER_NAME = "[REDACTED_NAME]"
PLACEHOLDER_EMAIL = "[REDACTED_EMAIL]"
PLACEHOLDER_PHONE = "[REDACTED_PHONE]"
PLACEHOLDER_POSTAL_CODE = "[REDACTED_POSTAL_CODE]"
PLACEHOLDER_URL = "[REDACTED_URL]"

_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})"
    r"(?![A-Za-z0-9\-]|\.[A-Za-z0-9\-])"  # Allow a sentence-ending period.
)

_URL_SCHEME_RE = re.compile(r"(?i)\bhttps?://[^\s<>()\[\]\"'`,;]+")
_URL_WWW_RE = re.compile(r"(?i)(?<![@\w/])\bwww\.[^\s<>()\[\]\"'`,;]+")
_URL_BARE_PROFILE_RE = re.compile(
    r"(?i)(?<![@\w/])\b(?:[a-z0-9\-]+\.)?"
    r"(?:linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|x\.com|twitter\.com|"
    r"medium\.com|dev\.to|stackoverflow\.com|portfolio\.io)/[^\s<>()\[\]\"'`,;]+"
)
_URL_LABELED_DOMAIN_RE = re.compile(
    r"(?i)(\b(?:portfolio|website|site|web|blog|homepage)\s*:\s*)"
    r"([a-z0-9](?:[a-z0-9\-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?)+(?:/[^\s<>()\[\]\"'`,;]*)?)"
)

# Official Canada Post FSA + LDU pattern (excludes unused letters D/F/I/O/Q/U and W/Z first)
_CA_POSTAL_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"([ABCEGHJKLMNPRSTVXY]\d[ABCEGHJKLMNPRSTVWXYZ][\s\-]?\d[ABCEGHJKLMNPRSTVWXYZ]\d)"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# North American 10-digit (with optional +1 / 1 prefix) and international +CC phone formats
_PHONE_NA_RE = re.compile(
    r"(?<!\w)(?:(?:\+?1[\s.\-]?)?(?:\(\d{3}\)|\d{3})[\s.\-]\d{3}[\s.\-]\d{4}"
    r"|(?:\+?1[\s.\-]?)?\(\d{3}\)\s*\d{3}[\s.\-]?\d{4})(?!\w)"
)
_PHONE_INTL_RE = re.compile(r"(?<!\w)\+\d{1,3}(?:[\s.\-]?\(?\d{1,4}\)?){2,5}(?!\w)")

_TRAILING_URL_PUNCT = ".,;:!?)]}>'\""


def sha256_text(text: str) -> str:
    """Compute hex SHA-256 digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item.strip())
    return out


def _strip_trailing_url_punct(raw_match: str) -> tuple[str, str]:
    trimmed = raw_match.rstrip(_TRAILING_URL_PUNCT)
    suffix = raw_match[len(trimmed) :]
    return trimmed, suffix


@dataclass
class ContactHeader:
    """Local-only contact header extracted from pasted resume text (never sent to LLMs)."""

    full_name: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    postal_codes: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "full_name": self.full_name,
            "emails": list(self.emails),
            "phones": list(self.phones),
            "postal_codes": list(self.postal_codes),
            "urls": list(self.urls),
        }


@dataclass
class ScrubResult:
    """Result of deterministic local PII scrubbing."""

    raw_sha256: str
    redacted_text: str
    redacted_sha256: str
    contact_header: ContactHeader
    redaction_counts: dict[str, int]
    warnings: list[str]


def _scrub_urls(text: str, captured: list[str]) -> tuple[str, int]:
    count = 0

    def _replace_direct(match: re.Match[str]) -> str:
        nonlocal count
        url, suffix = _strip_trailing_url_punct(match.group(0))
        if not url:
            return match.group(0)
        captured.append(url)
        count += 1
        return f"{PLACEHOLDER_URL}{suffix}"

    def _replace_labeled(match: re.Match[str]) -> str:
        nonlocal count
        prefix = match.group(1)
        url, suffix = _strip_trailing_url_punct(match.group(2))
        if not url or url.startswith("[REDACTED_"):
            return match.group(0)
        captured.append(url)
        count += 1
        return f"{prefix}{PLACEHOLDER_URL}{suffix}"

    text = _URL_SCHEME_RE.sub(_replace_direct, text)
    text = _URL_WWW_RE.sub(_replace_direct, text)
    text = _URL_BARE_PROFILE_RE.sub(_replace_direct, text)
    text = _URL_LABELED_DOMAIN_RE.sub(_replace_labeled, text)
    return text, count


def _scrub_phones(text: str, captured: list[str]) -> tuple[str, int]:
    count = 0

    def _replace_na(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 10 or (len(digits) == 11 and digits.startswith("1")):
            captured.append(raw)
            count += 1
            return PLACEHOLDER_PHONE
        return raw

    def _replace_intl(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if 8 <= len(digits) <= 15:
            captured.append(raw)
            count += 1
            return PLACEHOLDER_PHONE
        return raw

    text = _PHONE_NA_RE.sub(_replace_na, text)
    text = _PHONE_INTL_RE.sub(_replace_intl, text)
    return text, count


def _scrub_name(text: str, full_name: str, header_lines: int = 6) -> tuple[str, int]:
    clean_name = " ".join(full_name.split()).strip()
    if not clean_name:
        return text, 0

    count = 0
    parts = [p for p in re.split(r"[\s,]+", clean_name) if p]
    patterns: list[re.Pattern[str]] = []

    # 1. Exact full name with flexible whitespace (case-insensitive)
    if parts:
        joined = r"\s+".join(re.escape(p) for p in parts)
        patterns.append(re.compile(rf"(?i)(?<!\w){joined}(?!\w)"))

    # 2. First + Last skipping middle name(s), and "Last, First" ordering
    if len(parts) >= 2:
        first, last = parts[0], parts[-1]
        if len(parts) > 2:
            patterns.append(re.compile(rf"(?i)(?<!\w){re.escape(first)}\s+{re.escape(last)}(?!\w)"))
        patterns.append(re.compile(rf"(?i)(?<!\w){re.escape(last)}\s*,\s*{re.escape(first)}(?!\w)"))

    def _replace(_match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return PLACEHOLDER_NAME

    for pattern in patterns:
        text = pattern.sub(_replace, text)

    # 3. Scrub standalone individual name tokens (>= 3 chars) inside top contact header lines
    header_parts = [p for p in parts if len(p) >= 3]
    if header_parts:
        lines = text.splitlines(keepends=True)
        header_limit = min(header_lines, len(lines))
        for idx in range(header_limit):
            line = lines[idx]
            for part in header_parts:
                part_re = re.compile(rf"(?i)(?<!\w){re.escape(part)}(?!\w)")
                line = part_re.sub(_replace, line)
            lines[idx] = line
        text = "".join(lines)

    return text, count


def scrub_resume_pii(
    raw_text: str, full_name: str | None = None, *, header_lines: int = 6
) -> ScrubResult:
    """Deterministically scrub contact PII from resume text before any cloud LLM call.

    Extracts contact fields into a local-only ContactHeader and replaces matches in
    `redacted_text` with explicit placeholders.
    """
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    raw_hash = sha256_text(normalized)

    emails: list[str] = []
    urls: list[str] = []
    postal_codes: list[str] = []
    phones: list[str] = []
    warnings: list[str] = []

    text = normalized

    # 1. Emails first (so user@github.com isn't captured as a URL)
    email_count = 0

    def _replace_email(match: re.Match[str]) -> str:
        nonlocal email_count
        emails.append(match.group(1))
        email_count += 1
        return PLACEHOLDER_EMAIL

    text = _EMAIL_RE.sub(_replace_email, text)

    # 2. URLs (LinkedIn, GitHub, portfolios, http/https, www.)
    text, url_count = _scrub_urls(text, urls)

    # 3. Canadian postal codes
    postal_count = 0

    def _replace_postal(match: re.Match[str]) -> str:
        nonlocal postal_count
        postal_codes.append(match.group(1).upper())
        postal_count += 1
        return PLACEHOLDER_POSTAL_CODE

    text = _CA_POSTAL_RE.sub(_replace_postal, text)

    # 4. Phone numbers (North American + international, preserving years/metrics)
    text, phone_count = _scrub_phones(text, phones)

    # 5. User-entered full name
    cleaned_name = " ".join(full_name.split()).strip() if full_name else None
    name_count = 0
    if cleaned_name:
        text, name_count = _scrub_name(text, cleaned_name, header_lines)
    else:
        warnings.append(
            "No full_name was provided; review the top lines and redact your name if present."
        )

    contact_header = ContactHeader(
        full_name=cleaned_name,
        emails=_dedupe_preserve_order(emails),
        phones=_dedupe_preserve_order(phones),
        postal_codes=_dedupe_preserve_order(postal_codes),
        urls=_dedupe_preserve_order(urls),
    )

    counts = {
        "name": name_count,
        "email": email_count,
        "phone": phone_count,
        "postal_code": postal_count,
        "url": url_count,
    }

    if sum(counts.values()) == 0:
        warnings.append(
            "No contact PII patterns were detected automatically; review before confirming."
        )

    return ScrubResult(
        raw_sha256=raw_hash,
        redacted_text=text,
        redacted_sha256=sha256_text(text),
        contact_header=contact_header,
        redaction_counts=counts,
        warnings=warnings,
    )
