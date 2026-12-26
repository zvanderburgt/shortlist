"""Single-concurrency ARQ worker. Run with python -m app.worker."""

import asyncio
import json
import logging
from datetime import UTC

from arq import cron
from arq.connections import RedisSettings
from arq.worker import create_worker

from app.api.master import refresh_due
from app.api.sessions import cleanup_sessions
from app.config import get_settings
from app.db.session import dispose_engine, get_session_factory
from app.jobs.boards import Boards
from app.jobs.digest import deliver_digest, dispatch_digests
from app.jobs.discovery import HEALTH_KEY, JOB_TIMEOUT, check_sources, dispatch


async def startup(ctx):
    ctx["factory"] = get_session_factory()
    # ARQ shallow-copies ctx for each job. Keep host cooldowns and validators across jobs.
    ctx["boards"] = Boards()


async def shutdown(ctx):
    await dispose_engine()


def serialize(data):
    return json.dumps(data).encode()


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    functions = [check_sources, deliver_digest]
    cron_jobs = [
        cron(cleanup_sessions, minute={0, 15, 30, 45}, second=35, run_at_startup=True),
        cron(refresh_due, second={5, 25, 45}, run_at_startup=True),
        cron(dispatch_digests, second=15, run_at_startup=True),
        cron(dispatch, second=set(range(0, 60, 10)), run_at_startup=True),
    ]
    timezone = UTC
    on_startup = startup
    on_shutdown = shutdown
    job_serializer = serialize
    job_deserializer = json.loads
    max_jobs = 1
    job_timeout = JOB_TIMEOUT
    keep_result = 0
    health_check_interval = 15
    health_check_key = HEALTH_KEY
    log_results = False


async def main():
    worker = create_worker(WorkerSettings)
    try:
        await worker.async_run()
    except asyncio.CancelledError:
        pass
    finally:
        await worker.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
