"""Unit tests for deterministic local PII scrubbing and contact header extraction."""

from __future__ import annotations

from app.resume.pii import (
    PLACEHOLDER_EMAIL,
    PLACEHOLDER_NAME,
    PLACEHOLDER_PHONE,
    PLACEHOLDER_POSTAL_CODE,
    PLACEHOLDER_URL,
    scrub_resume_pii,
)

SYNTHETIC_RESUME = """Jordan Vance
Toronto, ON M5V 2T6 | +1 (416) 555-0199 | jordan.vance@example.test
linkedin.com/in/jordan-vance | https://github.com/jvance-dev | Portfolio: jvance.dev/work

EXPERIENCE
Senior Software Developer — Northstar Logistics (2021-2024)
- Built Python FastAPI services handling 15,000 requests/day with 99.95% uptime.
- Reduced p95 latency from 800ms to 200ms across PostgreSQL 16 queries.
- Reference contact note: Vance, Jordan maintained on-call runbooks (backup 416.555.0144).

EDUCATION
B.Sc. Computer Science — University of Waterloo (2016-2020), K1A-0B1
"""


def test_scrubs_all_pii_categories_and_extracts_local_contact_header() -> None:
    result = scrub_resume_pii(SYNTHETIC_RESUME, full_name="Jordan Vance")

    # No personal data left in redacted_text
    for sensitive in (
        "Jordan Vance",
        "Vance, Jordan",
        "jordan.vance@example.test",
        "416",
        "555-0199",
        "555.0144",
        "M5V 2T6",
        "K1A-0B1",
        "linkedin.com/in/jordan-vance",
        "https://github.com/jvance-dev",
        "jvance.dev/work",
    ):
        assert sensitive not in result.redacted_text, f"Leaked PII: {sensitive}"

    # Placeholders present
    assert PLACEHOLDER_NAME in result.redacted_text
    assert PLACEHOLDER_EMAIL in result.redacted_text
    assert PLACEHOLDER_PHONE in result.redacted_text
    assert PLACEHOLDER_POSTAL_CODE in result.redacted_text
    assert PLACEHOLDER_URL in result.redacted_text

    # Resume facts, year ranges, and metrics preserved intact
    assert "Northstar Logistics" in result.redacted_text
    assert "2021-2024" in result.redacted_text
    assert "2016-2020" in result.redacted_text
    assert "15,000 requests/day" in result.redacted_text
    assert "99.95% uptime" in result.redacted_text
    assert "800ms to 200ms" in result.redacted_text

    # Contact header populated locally
    header = result.contact_header
    assert header.full_name == "Jordan Vance"
    assert header.emails == ["jordan.vance@example.test"]
    assert len(header.phones) == 2
    assert header.postal_codes == ["M5V 2T6", "K1A-0B1"]
    assert "linkedin.com/in/jordan-vance" in header.urls
    assert "https://github.com/jvance-dev" in header.urls
    assert "jvance.dev/work" in header.urls

    assert result.redaction_counts["name"] >= 2
    assert result.redaction_counts["email"] == 1
    assert result.redaction_counts["phone"] == 2
    assert result.redaction_counts["postal_code"] == 2
    assert result.redaction_counts["url"] == 3
    assert len(result.raw_sha256) == 64
    assert len(result.redacted_sha256) == 64
    assert result.raw_sha256 != result.redacted_sha256


def test_scrub_handles_international_phone_and_compact_postal_code() -> None:
    text = "Contact: +44 20 7946 0958, postal l4w1s9, www.example-portfolio.ca/cv."
    result = scrub_resume_pii(text, full_name=None)

    assert "+44 20 7946 0958" not in result.redacted_text
    assert "l4w1s9" not in result.redacted_text
    assert "www.example-portfolio.ca/cv" not in result.redacted_text
    # Trailing sentence period should remain cleanly outside placeholder
    assert f"{PLACEHOLDER_URL}." in result.redacted_text
    assert result.contact_header.postal_codes == ["L4W1S9"]
    assert any("No full_name was provided" in w for w in result.warnings)


def test_scrub_does_not_corrupt_email_domain_as_url() -> None:
    text = "Email: dev.person@github.com\nCode: github.com/dev-person"
    result = scrub_resume_pii(text, full_name="Dev Person")

    assert result.contact_header.emails == ["dev.person@github.com"]
    assert result.contact_header.urls == ["github.com/dev-person"]
    assert result.redaction_counts["email"] == 1
    assert result.redaction_counts["url"] == 1


def test_scrub_is_deterministic_across_runs() -> None:
    first = scrub_resume_pii(SYNTHETIC_RESUME, full_name="Jordan Vance")
    second = scrub_resume_pii(SYNTHETIC_RESUME, full_name="Jordan Vance")
    assert first.redacted_text == second.redacted_text
    assert first.redacted_sha256 == second.redacted_sha256
    assert first.raw_sha256 == second.raw_sha256
