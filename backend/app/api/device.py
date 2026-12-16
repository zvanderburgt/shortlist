"""One private, expiring Codex-managed device authorization per registration."""

import asyncio
import re
import time
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.chatgpt import PrivateRoute, Slot
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import User
from app.llm import codex

router = APIRouter(prefix="/api/connection/device", tags=["connection"], route_class=PrivateRoute)
TTL = 600
VERIFY = "https://auth.openai.com/codex/device"
FAILED = "Codex sign-in failed. Check device authorization in ChatGPT settings and try again."


@dataclass
class Attempt:
    task: asyncio.Task | None = None
    deadline: float = 0
    message: str = ""


class Logins:
    def __init__(self):
        self.attempts = {}
        self.lock = asyncio.Lock()

    async def close(self):
        tasks = [a.task for a in self.attempts.values() if a.task and not a.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def login(self, user_id, slot, path, attempt, ready):
        try:
            async with codex.session(user_id, slot) as rpc:
                try:
                    async with asyncio.timeout(25):
                        result = await rpc.call("account/login/start", type="chatgptDeviceCode")
                except TimeoutError:
                    raise HTTPException(
                        504, "Device code request timed out. Check outbound HTTPS and retry."
                    ) from None
                if (
                    result["type"] != "chatgptDeviceCode"
                    or result["verificationUrl"] != VERIFY
                    or not re.fullmatch(r"[A-Za-z0-9-]{4,32}", result["userCode"])
                    or not result["loginId"]
                ):
                    raise HTTPException(
                        502, "Unexpected device login response. Check the pinned Codex version."
                    )
                login_id = result["loginId"]
                attempt.deadline = time.monotonic() + TTL
                if not ready.done():
                    ready.set_result(
                        {"verification_url": VERIFY, "code": result["userCode"], "expires_in": TTL}
                    )
                # The code is returned once. Neither status nor disk retains it.
                del result
                ready = None
                try:
                    async with asyncio.timeout(TTL):
                        while True:
                            method, data = await rpc.event()
                            if (
                                method != "account/login/completed"
                                or data.get("loginId") != login_id
                            ):
                                continue
                            if data["success"] is not True or not await rpc.account():
                                raise HTTPException(502, FAILED)
                            try:
                                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                                path.touch(mode=0o600)
                            except OSError:
                                raise HTTPException(
                                    503,
                                    "Cannot save login status. Check API key volume permissions.",
                                ) from None
                            return
                except (TimeoutError, asyncio.CancelledError) as exc:
                    attempt.message = (
                        "Device code expired."
                        if isinstance(exc, TimeoutError)
                        else "Sign-in canceled."
                    )
                    async with asyncio.timeout(3):
                        await rpc.call("account/login/cancel", loginId=login_id)
        except HTTPException as exc:
            attempt.message = attempt.message or exc.detail
        except Exception:
            attempt.message = attempt.message or FAILED
        finally:
            if ready is not None and not ready.done():
                ready.set_exception(HTTPException(502, attempt.message or FAILED))


def registration(
    request: Request,
    response: Response,
    slot: Slot,
    user: User = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
):
    if (
        request.method == "POST"
        and request.headers.get("content-type", "").split(";")[0] != "application/json"
    ):
        raise HTTPException(415, "Use JSON.")
    response.headers["Cache-Control"] = "no-store, private"
    return request.app.state.devices, codex.marker(cfg, user.id, slot), user.id, slot


@router.get("/{slot}")
async def status(reg=Depends(registration)):
    manager, path, user_id, slot = reg
    attempt = manager.attempts.get(path)
    if attempt and not attempt.task.done():
        return {
            "connected": False,
            "pending": True,
            "expires_in": max(0, int(attempt.deadline - time.monotonic())),
        }
    if not codex.SOCKET.is_socket():
        return {"connected": False, "message": codex.UNAVAILABLE}
    if path.exists():
        async with codex.session(user_id, slot) as rpc, asyncio.timeout(10):
            if await rpc.account():
                return {"connected": True}
            path.unlink(missing_ok=True)
    return {"connected": False, "message": attempt.message if attempt else ""}


@router.post("/{slot}/start")
async def start(reg=Depends(registration)):
    manager, path, user_id, slot = reg
    async with manager.lock:
        old = manager.attempts.get(path)
        if path.exists() or (old and not old.task.done()):
            raise HTTPException(409, "Cancel or disconnect the existing Codex sign-in first.")
        ready = asyncio.get_running_loop().create_future()
        attempt = Attempt()
        manager.attempts[path] = attempt
        attempt.task = asyncio.create_task(manager.login(user_id, slot, path, attempt, ready))
    return await ready


@router.post("/{slot}/cancel")
async def cancel(reg=Depends(registration)):
    manager, path, _, _ = reg
    async with manager.lock:
        attempt = manager.attempts.get(path)
        if attempt and not attempt.task.done():
            attempt.task.cancel()
            await asyncio.gather(attempt.task, return_exceptions=True)
    return {"connected": path.exists()}


@router.post("/{slot}/disconnect")
async def disconnect(reg=Depends(registration)):
    manager, path, user_id, slot = reg
    async with manager.lock:
        old = manager.attempts.get(path)
        if old and not old.task.done():
            raise HTTPException(409, "Cancel the pending Codex sign-in first.")
        async with codex.session(user_id, slot) as rpc, asyncio.timeout(15):
            await rpc.call("account/logout")
            path.unlink(missing_ok=True)
            manager.attempts.pop(path, None)
    return {"connected": False}
