"""Private, temporary loopback listener. OAuth queries never enter web access logs."""

import asyncio
import json
import re
import secrets
import time
from ipaddress import ip_address, ip_network
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.llm.siwc import DYNAMIC, ISSUER, REDIRECT, Grant, authorization
from app.llm.vault import cipher


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                response = await handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
                raise
            response.headers.setdefault("Cache-Control", "no-store")
            return response

        return handle


router = APIRouter(prefix="/api/connection/chatgpt", tags=["connection"], route_class=PrivateRoute)
INVALID = "Check the complete return URL and use the tab where you started sign-in."
EXPIRED = "Sign-in expired or already completed. Check connection status or start again."


TAILNET_V4 = ip_network("100.64.0.0/10")
TAILNET_V6 = ip_network("fd7a:115c:a1e0::/48")
DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


def private_http_address(origin: str) -> bool:
    # An address is only a hint. The operator must restrict access to the tailnet.
    try:
        parsed = urlsplit(origin)
        name = parsed.hostname
        if not name or parsed.port == 0:
            return False
    except ValueError:
        return False
    if name == "localhost" or re.fullmatch(rf"{DNS_LABEL}\.{DNS_LABEL}\.ts\.net", name):
        return True
    try:
        address = ip_address(name)
    except ValueError:
        return False
    return name in ("127.0.0.1", "::1") or address in TAILNET_V4 or address in TAILNET_V6


LAN_NETWORKS = tuple(
    ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def lan_origin(host: str) -> str | None:
    # Never accept a supplied target URL or resolve arbitrary hostnames here.
    origin = "http://" + host
    if len(host) > 260 or private_http_address(origin):
        return None
    try:
        parsed = urlsplit(origin)
        name = parsed.hostname
        if not name or parsed.port == 0:
            return None
        authority = f"[{name}]" if ":" in name else name
        if parsed.port is not None:
            authority += f":{parsed.port}"
        if authority != host:
            return None
    except ValueError:
        return None
    try:
        address = ip_address(name)
    except ValueError:
        if (
            all(re.fullmatch(DNS_LABEL, label) for label in name.split("."))
            and not name.isnumeric()
            and ("." not in name or name.endswith((".lan", ".local", ".internal", ".home.arpa")))
        ):
            return origin
        return None
    return origin if any(address in network for network in LAN_NETWORKS) else None


def same_origin(request):
    # TLS can terminate at the private reverse proxy. Require the original Host.
    headers = request.headers
    if (
        len(headers.getlist("origin")) != 1
        or len(headers.getlist("host")) != 1
        or headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        return None
    origin = headers["origin"]
    host = headers["host"]
    if not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?", host):
        return None
    return origin if origin in ("https://" + host, "http://" + host) else None


def private_origin(request, grant):
    origin = same_origin(request)
    if origin and (
        origin.startswith("https://")
        or private_http_address(origin)
        or origin == grant.cfg.chatgpt_http_origin.strip().removesuffix("/")
    ):
        return origin
    return None


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def callback_params(url):
    # Match the literal redirect before decoding. Never navigate to the pasted URL.
    if (
        not isinstance(url, str)
        or not url.startswith(REDIRECT + "?")
        or not re.fullmatch(r"[!-~]{1,8192}", url)
        or re.search(r"#|\\|%(?![0-9a-fA-F]{2})", url)
    ):
        raise ValueError
    params = unique(
        parse_qsl(
            url[len(REDIRECT) + 1 :],
            max_num_fields=8,
            strict_parsing=True,
            keep_blank_values=True,
            errors="strict",
        )
    )
    allowed = {
        "state",
        "code",
        "client_id",
        "iss",
        "scope",
        "error",
        "error_description",
        "error_uri",
    }
    if (
        params.keys() - allowed
        or params.get("iss", ISSUER) != ISSUER
        or not params.get("state")
        or ("code" in params) == ("error" in params)
        or ("code" in params and ("error_description" in params or "error_uri" in params))
        or any(not re.fullmatch(r"[ -~]{1,4096}", v) for v in params.values())
        or any(" " in params.get(k, "") for k in ("state", "code", "client_id", "error"))
        or (
            "client_id" in params
            and (
                params["client_id"] == DYNAMIC
                or not re.fullmatch(r"[a-zA-Z0-9._~-]{1,256}", params["client_id"])
            )
        )
    ):
        raise ValueError
    return params


Slot = Literal["fast", "deep"]


class SignIn:
    def __init__(self):
        self.server = None
        self.pending = None
        self.timer = None
        self.results = {}
        self.lock = asyncio.Lock()

    def close(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.server:
            self.server.close()
        self.server = None
        self.pending = None

    def cancel(self, name):
        if self.pending and self.pending[0].name == name:
            self.close()
        self.results.pop(name, None)

    async def start(self, grant, origin=None):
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
            attempt.update(
                deadline=time.monotonic() + 300, origin=origin, proof=secrets.token_urlsafe(32)
            )
            self.pending = (grant, attempt)
            self.results[grant.name] = {"pending": True}

            def expire():
                if self.pending and self.pending[1] is attempt:
                    self.close()
                    self.results[grant.name] = {"message": "Sign-in timed out. Start again."}

            self.timer = asyncio.get_running_loop().call_later(300, expire)
            return {
                "authorization_url": url,
                **({"manual_proof": attempt["proof"]} if origin else {}),
            }

    async def callback(self, params, *, owner=None, origin=None, proof=None):
        async with self.lock:
            if not self.pending:
                raise HTTPException(409, EXPIRED)
            grant, attempt = self.pending
            if time.monotonic() >= attempt["deadline"]:
                self.close()
                self.results[grant.name] = {"message": EXPIRED}
                raise HTTPException(409, EXPIRED)
            if owner is not None and (
                owner != grant.name
                or not origin
                or origin != attempt["origin"]
                or not secrets.compare_digest(proof, attempt["proof"])
            ):
                raise HTTPException(403, INVALID)
            client = params.get("client_id", attempt["client_id"])
            if (
                not secrets.compare_digest(params["state"], attempt["state"])
                or (attempt["client_id"] != DYNAMIC and client != attempt["client_id"])
                or ("code" in params and client == DYNAMIC)
            ):
                raise HTTPException(400, INVALID)
            self.close()
            if "error" in params:
                self.results[grant.name] = {"message": "Sign-in declined. Start again to retry."}
                return False
            try:
                welcome = await grant.finish(attempt, params)
                self.results[grant.name] = {"welcome": welcome}
                return True
            except Exception:
                self.results[grant.name] = {
                    "message": "Sign-in failed. Check account access and storage. Retry."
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
            try:
                success = await self.callback(callback_params("http://127.0.0.1:1455" + target))
            except (HTTPException, ValueError):
                success = False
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
    # An explicit deployment setting takes precedence. Never mutate cached settings.
    if not cfg.chatgpt_http_origin and user.chatgpt_http_origin:
        cfg = cfg.model_copy(update={"chatgpt_http_origin": user.chatgpt_http_origin})
    return Grant(cfg, user.id, slot)


@router.post("/{slot}/lan")
async def set_lan(
    request: Request,
    grant: Grant = Depends(registration),
    user: User = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_db),
):
    origin = same_origin(request)
    if cfg.chatgpt_http_origin or not origin or origin != lan_origin(request.headers["host"]):
        raise HTTPException(403, "Use this setting only from your private LAN address.")
    try:
        body = json.loads(await request.body(), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid LAN setting.") from None
    if (
        not isinstance(body, dict)
        or body.keys() != {"origin", "trust"}
        or body["origin"] != origin
        or type(body["trust"]) is not bool
    ):
        raise HTTPException(400, "Confirm this exact Shortlist address and port.")
    if not body["trust"] and user.chatgpt_http_origin != origin:
        raise HTTPException(409, "This address is no longer trusted. Reload setup.")
    listener = request.app.state.signin
    async with listener.lock:
        previous = user.chatgpt_http_origin
        user.chatgpt_http_origin = origin if body["trust"] else None
        await db.commit()
        # Re-approving an address must not revive an earlier paste attempt.
        if previous and previous != user.chatgpt_http_origin and listener.pending:
            pending, attempt = listener.pending
            if attempt["origin"] == previous and pending.name in {
                Grant(cfg, user.id, slot).name for slot in ("fast", "deep")
            }:
                listener.cancel(pending.name)
    return {"lan_trusted": body["trust"]}


@router.post("/{slot}/start")
async def start(request: Request, grant: Grant = Depends(registration)):
    origin = private_origin(request, grant)
    result = await request.app.state.signin.start(grant, origin)
    if not origin:
        browser = request.headers.get("origin")
        host = request.headers.get("host")
        if not browser or browser == "null":
            message = "The browser origin is missing. Open Shortlist directly in a new tab."
        elif request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            message = "Open Shortlist directly in a new tab and restart sign-in."
        elif browser not in (f"http://{host}", f"https://{host}"):
            message = "The proxy must preserve the original Shortlist hostname and port."
        else:
            result["manual_http_setup"] = browser.startswith("http://")
            message = (
                "Open Shortlist directly using its Tailscale IP, full .ts.net name, "
                "private HTTPS address or localhost. Start a new sign-in there."
            )
        result["manual_problem"] = "Pasting is disabled. " + message
    return result


@router.post("/{slot}/callback")
async def deliver(request: Request, grant: Grant = Depends(registration)):
    origin = private_origin(request, grant)
    if not origin or request.scope["query_string"]:
        raise HTTPException(
            403, "Use the same trusted Shortlist address and port where you started sign-in."
        )
    # Parse manually so validation errors cannot reflect any part of the callback.
    try:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 10000:
                raise HTTPException(413, INVALID)
            body.extend(chunk)
        data = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(data, dict) or data.keys() != {"url", "proof"}:
            raise ValueError
        proof = data["proof"]
        if not isinstance(proof, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", proof):
            raise ValueError
        params = callback_params(data["url"])
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, INVALID) from None
    await request.app.state.signin.callback(params, owner=grant.name, origin=origin, proof=proof)
    # As with automatic delivery, the existing status endpoint reports the outcome.
    return {"received": True}


@router.get("/{slot}")
async def status(
    request: Request,
    grant: Grant = Depends(registration),
    cfg: Settings = Depends(get_settings),
):
    result = request.app.state.signin.results.get(grant.name, {})
    if not result.get("pending"):
        request.app.state.signin.results.pop(grant.name, None)
    response = {**grant.status(), **result}
    if not cfg.chatgpt_http_origin and (origin := lan_origin(request.headers.get("host", ""))):
        response["lan_trusted"] = origin == grant.cfg.chatgpt_http_origin
    return response


@router.post("/{slot}/disconnect")
async def disconnect(request: Request, grant: Grant = Depends(registration)):
    listener = request.app.state.signin
    async with listener.lock:
        listener.cancel(grant.name)
        confirmed = await grant.disconnect()
        return {**grant.status(), "revoked": confirmed}
