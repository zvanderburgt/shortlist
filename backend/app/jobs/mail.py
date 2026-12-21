"""Authenticated SMTP with mandatory certificate verification and no plaintext fallback."""

import json
import smtplib
import ssl
from email.message import EmailMessage
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from app.jobs.sources import Schedule
from app.llm.vault import cipher


class Mail(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["smtp", "resend"] = "smtp"
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]*$")
    port: Literal[465, 587, 2525] = 587
    username: str = Field(min_length=1, max_length=254)
    sender: EmailStr
    recipient: EmailStr

    @field_validator("sender", "recipient", "username")
    @classmethod
    def ascii_address(cls, value):
        if not value.isascii() or not value.isprintable():
            raise ValueError("Use an ASCII address or login.")
        return value

    @model_validator(mode="after")
    def preset(self):
        if self.provider == "resend" and (self.host, self.port, self.username) != (
            "smtp.resend.com",
            587,
            "resend",
        ):
            raise ValueError("Use the Resend SMTP preset.")
        return self

    def account(self):
        return self.model_dump(exclude={"recipient"})


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=0, ge=0)
    at: str = "07:00"
    timezone: str = "America/Toronto"
    min_fit: int = Field(default=50, ge=0, le=100)
    limit: int = Field(default=5, ge=1, le=10)
    enabled: bool = False
    empty: bool = False
    personalized: bool = False
    include_watch: bool = Field(False, strict=True)

    def schedule(self):
        return Schedule(enabled=True, at=self.at, timezone=self.timezone)

    @model_validator(mode="after")
    def valid_time(self):
        self.schedule()
        return self


class Update(Preferences):
    mail: Mail | None = None
    password: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def configured(self):
        if self.enabled and not self.mail:
            raise ValueError("Configure a sender before enabling email.")
        return self


def seal(settings, owner, mail, password):
    raw = json.dumps({"owner": str(owner), "mail": mail.model_dump(), "password": password})
    return cipher(settings, create=True).encrypt(raw.encode()).decode()


def unseal(settings, user):
    data = json.loads(cipher(settings).decrypt(user.smtp_secret.encode()))
    if data["owner"] != str(user.id):
        raise ValueError("Wrong owner")
    return Mail.model_validate(data["mail"]), data["password"]


def append_items(lines, items):
    for item in items:
        rating = f"{item['fit']}/100" if item["fit"] is not None else "Fast pending"
        if item.get("tier"):
            rating = f"Opportunity · {item['tier'].title()}"
        if item.get("held"):
            rating = (
                f"{rating} · Needs clarification"
                if item["fit"] is not None or item.get("tier")
                else "Needs clarification"
            )
        elif item.get("provisional"):
            rating = f"Provisional estimate · {rating}"
        lines.extend(
            [
                f"{item['title']} · {item['company']} · {rating}",
                f"{item['source']} · {item['url']}",
            ]
        )
        if item.get("terms"):
            lines.append("Shared terms · " + ", ".join(item["terms"]))
        lines.append("")


def message(mail, row, *, include_watch=False):
    msg = EmailMessage()
    msg["From"] = mail.sender
    msg["To"] = mail.recipient
    msg["Message-ID"] = f"<{row.id}@{mail.sender.split('@')[-1]}>"
    if not row.digest_date:
        msg["Subject"] = "Shortlist test email"
        msg.set_content(
            "Your Shortlist SMTP connection is working. No job or profile details were included."
        )
        return msg
    report = row.report
    msg["Subject"] = f"Shortlist · {row.digest_date} · {report['matches']} new matches"
    lines = [f"{report['matches']} new matches at {report['min_fit']} or higher.", ""]
    append_items(lines, report["top"])
    if include_watch and report.get("watch"):
        count = report["watch_count"]
        msg.replace_header("Subject", f"{msg['Subject']} · {count} on Watch")
        lines.extend([f"Watch · {count} for review", ""])
        append_items(lines, report["watch"])
    if report["warnings"]:
        lines.append("Some checks need attention. See Shortlist for details.")
    lines.append("Review availability and eligibility on the original job sites.")
    msg.set_content("\n".join(lines))
    return msg


def send(mail, password, msg):
    """Return safe status codes. Never include SMTP replies in logs or responses."""
    client = None
    submitted = False
    try:
        context = ssl.create_default_context()
        if mail.port == 465:
            client = smtplib.SMTP_SSL(mail.host, mail.port, timeout=8, context=context)
        else:
            client = smtplib.SMTP(mail.host, mail.port, timeout=8)
            client.starttls(context=context)
        client.login(mail.username, password)
        submitted = True
        client.send_message(msg)
        return "sent", None
    except smtplib.SMTPAuthenticationError:
        return "failed", "authentication"
    except (ssl.SSLError, smtplib.SMTPNotSupportedError):
        return "failed", "tls"
    except smtplib.SMTPRecipientsRefused:
        return "failed", "recipient"
    except smtplib.SMTPSenderRefused:
        return "failed", "sender"
    except smtplib.SMTPResponseException as exc:
        return ("retry" if 400 <= exc.smtp_code < 500 else "failed"), "rejected"
    except OSError:
        return ("unknown", "interrupted") if submitted else ("retry", "connection")
    finally:
        if client:
            try:
                client.close()
            except OSError:
                pass
