"""OpenAI's public-client sign-in and renewable credentials for a self-hosted host."""

import asyncio
import base64
import fcntl
import hashlib
import json
import os
import secrets
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from app.config import Settings
from app.llm.catalog import read_json
from app.llm.vault import cipher

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
METADATA = ISSUER + "/.well-known/openid-configuration"
JWKS = ISSUER + "/.well-known/jwks.json"
REVOKE = ISSUER + "/api/accounts/oauth/revoke"
REDIRECT = "http://127.0.0.1:1455/auth/callback"
DYNAMIC = "dynamic_agent_client"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED = {"chatgpt.tokens.use.direct", "resource.invoke", "offline_access"}
TERMINAL = {
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
}
RECONNECT = "Reconnect ChatGPT and allow plan usage, or select another provider."
TEMPORARY = "ChatGPT sign-in service unavailable. Try again later."


def host_id(cfg: Settings) -> str:
    folder = cfg.provider_key_dir
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "host-id"
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write(uuid.uuid4().urn)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        pass
    host = path.read_text().strip()
    if not host.startswith("urn:uuid:") or uuid.UUID(host).version != 4:
        raise ValueError("Invalid host ID")
    return host


def authorization(cfg, record):
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    params = dict(
        client_id=record.get("client_id", DYNAMIC),
        ext_agent_host_id=host_id(cfg),
        response_type="code",
        redirect_uri=REDIRECT,
        scope=SCOPES,
        resource=RESOURCE,
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        code_challenge_method="S256",
        code_challenge=challenge.rstrip(b"=").decode(),
    )
    if params["client_id"] == DYNAMIC:
        params["agent_name_hint"] = "Shortlist"
    elif record.get("disabled"):
        params["prompt"] = "consent"
    return AUTHORIZE + "?" + urlencode(params), dict(
        state=params["state"],
        nonce=params["nonce"],
        verifier=verifier,
        client_id=params["client_id"],
    )


async def verify_id(raw, client_id, nonce, subject):
    try:
        header = jwt.get_unverified_header(raw)
        keys = (await read_json(JWKS, {}, 256_000))["keys"]
        key = next(
            k
            for k in keys
            if k["kid"] == header["kid"]
            and k["kty"] == "RSA"
            and k.get("use", "sig") == "sig"
            and k.get("alg", "RS256") == "RS256"
        )
        claims = jwt.decode(
            raw,
            jwt.PyJWK.from_dict(key, algorithm="RS256").key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=ISSUER,
            options={"require": ["iss", "aud", "exp", "sub"]},
        )
        if not claims["sub"] or (nonce and claims.get("nonce") != nonce):
            raise ValueError
        if subject and claims["sub"] != subject:
            raise ValueError
        if claims.get("azp", client_id) != client_id:
            raise ValueError
        return claims["sub"]
    except (jwt.PyJWTError, TypeError, KeyError, StopIteration, ValueError, AttributeError):
        raise HTTPException(
            400, "ChatGPT identity could not be verified. Restart sign-in."
        ) from None


async def form(url, **values):
    async with httpx.AsyncClient(timeout=12, trust_env=False, follow_redirects=False) as client:
        return await client.post(url, data=values)


def mapping(record):
    return {k: record[k] for k in ("client_id", "sub", "welcomed", "disabled") if k in record}


class Grant:
    def __init__(self, cfg: Settings, user_id: uuid.UUID, slot: str):
        if slot not in ("fast", "deep"):
            raise ValueError("Unknown registration")
        self.cfg = cfg
        self.name = f"chatgpt-{uuid.UUID(str(user_id))}-{slot}"
        self.path = cfg.provider_key_dir / (self.name + ".enc")

    @asynccontextmanager
    async def locked(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.05)
            yield

    def read(self):
        if not self.path.exists():
            return {}
        try:
            record = json.loads(cipher(self.cfg).decrypt(self.path.read_bytes()))
            if record.pop("owner") != self.name:
                raise ValueError
            return record
        except (InvalidToken, OSError, ValueError, KeyError):
            raise HTTPException(
                503, "Restore the ChatGPT credential file and server key."
            ) from None

    def save(self, record):
        data = json.dumps({**record, "owner": self.name}).encode()
        encrypted = cipher(self.cfg, create=True).encrypt(data)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            try:
                f.write(encrypted)
                f.flush()
                os.fsync(f.fileno())
                os.replace(f.name, self.path)
            finally:
                Path(f.name).unlink(missing_ok=True)

    def status(self):
        record = self.read()
        enabled = bool(
            record.get("access_token")
            and not record.get("disabled")
            and record.get("renew_until", 0) > time.time()
        )
        return {
            "connected": enabled,
            "registered": bool(record),
            "account": "Account " + hashlib.sha256(record["client_id"].encode()).hexdigest()[:8]
            if record
            else None,
        }

    async def exchange(self, record, client_id, nonce=None, **grant):
        try:
            response = await form(TOKEN, client_id=client_id, resource=RESOURCE, **grant)
            data = response.json()
            if response.status_code != 200:
                error = data.get("error")
                if isinstance(error, dict):
                    error = error.get("code")
                if error in TERMINAL:
                    if nonce is None:
                        self.save(mapping(record))
                    elif not record:
                        self.save({"client_id": client_id})
                    raise HTTPException(428, RECONNECT)
                raise HTTPException(503, TEMPORARY)
            now = time.time()
            if data.get("token_type", "Bearer").lower() != "bearer":
                raise ValueError
            scope = data.get("scope", record.get("scope", "") if nonce is None else "")
            disabled = not REQUIRED.issubset(scope.split())
            if disabled and not data.get("refresh_token"):
                sub = await verify_id(data["id_token"], client_id, nonce, record.get("sub"))
                self.save({**mapping(record), "client_id": client_id, "sub": sub, "disabled": True})
                raise HTTPException(428, RECONNECT)
            for key in ("access_token", "refresh_token"):
                if not isinstance(data[key], str) or not data[key] or not data[key].isprintable():
                    raise ValueError
            sub = record.get("sub")
            if nonce or data.get("id_token"):
                sub = await verify_id(data["id_token"], client_id, nonce, sub)
            lifetime = int(data["expires_in"])
            if lifetime <= 0:
                raise ValueError
            earliest = data.get("earliest_refresh_at") or 0
            if isinstance(earliest, str) and not earliest.isdigit():
                earliest = datetime.fromisoformat(earliest).timestamp()
            updated = dict(
                client_id=client_id,
                sub=sub,
                scope=scope,
                id_token=data.get("id_token", record.get("id_token")),
                disabled=disabled,
                access_token=data["access_token"],
                refresh_token=data["refresh_token"],
                expires=now + lifetime,
                earliest=float(earliest),
                renew_until=now + 30 * 86400,
                welcomed=record.get("welcomed", False) or not disabled,
            )
            self.save(updated)
            if disabled:
                raise HTTPException(428, RECONNECT)
            return updated
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            httpx.HTTPError,
            OSError,
            TimeoutError,
        ):
            raise HTTPException(503, TEMPORARY) from None

    async def finish(self, pending, params):
        if not secrets.compare_digest(pending["state"].encode(), params.get("state", "").encode()):
            raise HTTPException(400, "Sign-in state mismatch.")
        client_id = params.get("client_id", pending["client_id"])
        if params.get("error") or not params.get("code") or not client_id or client_id == DYNAMIC:
            raise HTTPException(400, "Sign-in declined or incomplete. Start again.")
        async with self.locked():
            record = self.read()
            if pending["client_id"] != record.get("client_id", DYNAMIC) or (
                record and client_id != record["client_id"]
            ):
                raise HTTPException(400, "ChatGPT registration changed. Start again.")
            await self.exchange(
                record,
                client_id,
                pending["nonce"],
                grant_type="authorization_code",
                code=params["code"],
                redirect_uri=REDIRECT,
                code_verifier=pending["verifier"],
            )
            return not record.get("welcomed")

    async def token(self):
        async with self.locked():
            record = self.read()
            now = time.time()
            if not record.get("refresh_token") or record.get("disabled"):
                raise HTTPException(428, RECONNECT)
            if now >= record["renew_until"]:
                self.save(mapping(record))
                raise HTTPException(428, RECONNECT)
            if now >= record["expires"] - 90 and now >= record["earliest"]:
                record = await self.exchange(
                    record,
                    record["client_id"],
                    grant_type="refresh_token",
                    refresh_token=record["refresh_token"],
                )
            if time.time() >= record["expires"]:
                raise HTTPException(503, TEMPORARY)
            return record["access_token"]

    async def disconnect(self):
        async with self.locked():
            record = self.read()
            if not record.get("refresh_token"):
                return True
            confirmed = False
            try:
                for attempt in range(2):
                    try:
                        metadata = await read_json(METADATA, {}, 64000)
                        if (
                            metadata.get("issuer") != ISSUER
                            or metadata.get("revocation_endpoint") != REVOKE
                        ):
                            break
                        revoked = await form(
                            REVOKE,
                            client_id=record["client_id"],
                            token=record["refresh_token"],
                            token_type_hint="refresh_token",
                        )
                        confirmed = revoked.status_code == 200
                        if revoked.status_code < 500:
                            break
                    except (httpx.HTTPError, TimeoutError, ValueError):
                        pass
                    if not attempt:
                        await asyncio.sleep(0.3)
            finally:
                self.save(mapping(record))
            return confirmed
