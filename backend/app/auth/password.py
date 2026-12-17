"""One-owner password mode for the single-process API."""

import asyncio
import base64
import json
import secrets
import time
from collections import deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.config import Settings, get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])
HASHER = PasswordHasher(memory_cost=32768, time_cost=3, parallelism=1)
COOKIE = "__Host-shortlist"
TTL = 12 * 3600


class Sessions:
    def __init__(self):
        self.expires = {}
        self.attempts = deque()
        self.lock = asyncio.Lock()

    def require(self, request):
        if self.expires.get(request.cookies.get(COOKIE), 0) <= time.monotonic():
            raise HTTPException(
                401, "Sign in to Shortlist.", headers={"WWW-Authenticate": "ShortlistPassword"}
            )
        if request.method not in ("GET", "HEAD"):
            check_client(request)


def check_client(request):
    if request.headers.get("X-Shortlist-Client") != "web":
        raise HTTPException(403, "Use the Shortlist app.")


@router.post("/login", status_code=204)
async def login(request: Request, response: Response, cfg: Settings = Depends(get_settings)):
    check_client(request)
    if cfg.auth_mode != "password":
        raise HTTPException(404)
    if not cfg.app_password_hash:
        raise HTTPException(503, "Configure APP_PASSWORD_HASH on the server.")
    try:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 8192:
                raise ValueError()
            data.extend(chunk)
        body = json.loads(data)
        password = body.get("password")
        if not isinstance(password, str) or not 1 <= len(password) <= 512:
            raise ValueError()
    except (ValueError, AttributeError, RecursionError):
        raise HTTPException(400, "Enter a password up to 512 characters.") from None
    sessions = request.app.state.sessions
    async with sessions.lock:
        now = time.monotonic()
        while sessions.attempts and sessions.attempts[0] <= now - 60:
            sessions.attempts.popleft()
        if len(sessions.attempts) >= 5:
            raise HTTPException(429, "Too many sign-in attempts. Wait one minute.")
        sessions.attempts.append(now)
        try:
            encoded = base64.b64decode(cfg.app_password_hash, validate=True)
            if not encoded.startswith(b"$argon2id$"):
                raise ValueError()
            await asyncio.to_thread(HASHER.verify, encoded, password)
        except VerifyMismatchError:
            raise HTTPException(401, "Incorrect password.") from None
        except (ValueError, InvalidHashError, VerificationError):
            raise HTTPException(503, "Check APP_PASSWORD_HASH on the server.") from None
        sessions.attempts.clear()
        sessions.expires = {key: end for key, end in sessions.expires.items() if end > now}
        sessions.expires.pop(request.cookies.get(COOKIE), None)
        if len(sessions.expires) >= 16:
            sessions.expires.pop(next(iter(sessions.expires)))
        token = secrets.token_urlsafe(32)
        sessions.expires[token] = now + TTL
        response.set_cookie(
            COOKIE, token, max_age=TTL, httponly=True, secure=True, samesite="strict", path="/"
        )


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response):
    check_client(request)
    request.app.state.sessions.expires.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")


if __name__ == "__main__":
    from getpass import getpass

    value = getpass("New Shortlist password (15–512 characters): ")
    if not 15 <= len(value) <= 512 or value != getpass("Repeat password: "):
        raise SystemExit("Check the password length and repeat it exactly.")
    print("APP_PASSWORD_HASH=" + base64.b64encode(HASHER.hash(value).encode()).decode())
