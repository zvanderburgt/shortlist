"""Private, temporary loopback listener. OAuth queries never enter web access logs."""

import asyncio
import secrets
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import User
from app.llm.siwc import Grant, authorization
from app.llm.vault import cipher

router = APIRouter(prefix="/api/connection/chatgpt", tags=["connection"])
Slot = Literal["fast", "deep"]


class SignIn:
    def __init__(self):
        self.server = None
        self.pending = None
        self.results = {}
        self.lock = asyncio.Lock()

    def close(self):
        if self.server:
            self.server.close()
        self.server = None
        self.pending = None

    def cancel(self, name):
        if self.pending and self.pending[0].name == name:
            self.close()
        self.results.pop(name, None)

    async def start(self, grant):
        async with self.lock:
            if self.pending:
                if self.pending[0].name != grant.name:
                    raise HTTPException(409, "Finish the other ChatGPT sign-in first.")
                self.close()
            try:
                cipher(grant.cfg, create=True)
                url, attempt = authorization(grant.cfg, grant.read())
                host = "0.0.0.0" if grant.cfg.siwc_container else "127.0.0.1"
                self.server = await asyncio.start_server(self.receive, host, 1455, limit=16384)
            except (OSError, ValueError):
                raise HTTPException(
                    503, "Check the private key volume and callback port 1455."
                ) from None
            self.pending = (grant, attempt)
            self.results[grant.name] = {"pending": True}

            def expire():
                if self.pending and self.pending[1] is attempt:
                    self.close()
                    self.results[grant.name] = {"message": "Sign-in timed out. Start again."}

            asyncio.get_running_loop().call_later(300, expire)
            return {"authorization_url": url}

    async def callback(self, params):
        async with self.lock:
            if not self.pending or not secrets.compare_digest(
                params.get("state", "").encode(), self.pending[1]["state"].encode()
            ):
                return False
            grant, attempt = self.pending
            self.close()
            try:
                welcome = await grant.finish(attempt, params)
                self.results[grant.name] = {"welcome": welcome}
                return True
            except HTTPException as exc:
                self.results[grant.name] = {"message": exc.detail}
            except Exception:
                self.results[grant.name] = {
                    "message": "Sign-in failed. Check server storage and retry."
                }
            return False

    async def receive(self, reader, writer):
        # Dedicated GET-only socket. No request logging, redirects or reflected input.
        try:
            header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            line, *headers = header.decode("ascii").split("\r\n")
            method, target, _ = line.split()
            uri = urlsplit(target)
            hosts = [h.lower() for h in headers if h.lower().startswith("host:")]
            if method != "GET" or uri.path != "/auth/callback" or hosts != ["host: 127.0.0.1:1455"]:
                return
            pairs = parse_qsl(uri.query, max_num_fields=24, keep_blank_values=True)
            success = len(dict(pairs)) == len(pairs) and await self.callback(dict(pairs))
            status = "200 OK" if success else "400 Bad Request"
            message = "Connected." if success else "Sign-in failed or expired."
            writer.write(
                (
                    f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\n"
                    "Referrer-Policy: no-referrer\r\nConnection: close\r\n\r\n"
                    f"{message} Close this tab and return to Shortlist."
                ).encode()
            )
            await writer.drain()
        except (
            ValueError,
            TimeoutError,
            OSError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            pass
        finally:
            writer.close()


def registration(
    slot: Slot,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
):
    if (
        request.method == "POST"
        and request.headers.get("content-type", "").split(";")[0] != "application/json"
    ):
        raise HTTPException(415, "Use JSON.")
    response.headers["Cache-Control"] = "no-store"
    return Grant(cfg, user.id, slot)


@router.post("/{slot}/start")
async def start(request: Request, grant: Grant = Depends(registration)):
    return await request.app.state.signin.start(grant)


@router.get("/{slot}")
async def status(request: Request, grant: Grant = Depends(registration)):
    result = request.app.state.signin.results.get(grant.name, {})
    if not result.get("pending"):
        request.app.state.signin.results.pop(grant.name, None)
    return {**grant.status(), **result}


@router.post("/{slot}/disconnect")
async def disconnect(request: Request, grant: Grant = Depends(registration)):
    listener = request.app.state.signin
    async with listener.lock:
        listener.cancel(grant.name)
        confirmed = await grant.disconnect()
        return {**grant.status(), "revoked": confirmed}
