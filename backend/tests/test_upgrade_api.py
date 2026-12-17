import asyncio

from app.api import upgrade
from tests.conftest import _make_client_for_user


async def test_upgrade_requires_confirmation_and_only_sends_fixed_commands(
    test_env, monkeypatch, tmp_path
):
    factory, owner, _, settings = test_env
    path = str(tmp_path / "control.sock")
    monkeypatch.setattr(upgrade, "SOCKET", path)
    commands = []

    async def respond(reader, writer):
        commands.append(await reader.readline())
        writer.write(b'{"state":"running","revision":"abcd123"}\n')
        await writer.drain()
        writer.close()

    url = "/api/ops/upgrade"
    async with _make_client_for_user(factory, owner, settings) as client:
        assert (await client.get(url)).json()["state"] == "disabled"
        async with await asyncio.start_unix_server(respond, path):
            assert (await client.post(url)).status_code == 422
            assert (
                await client.post(url + "?confirm=main", headers={"X-Shortlist-Client": ""})
            ).status_code == 403
            assert not commands
            started = await client.post(
                url + "?confirm=main", headers={"X-Shortlist-Client": "web"}
            )
            assert started.status_code == 202
            assert (await client.get(url)).json()["state"] == "running"
            assert commands == [b"upgrade\n", b"status\n"]
