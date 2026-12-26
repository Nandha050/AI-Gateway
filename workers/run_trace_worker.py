from __future__ import annotations

import asyncio
import logging
import signal

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.workers.trace_worker import TraceWorker

logger = logging.getLogger(__name__)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    db_manager = DatabaseManager(settings)
    redis_manager = RedisManager(settings)
    # Blocking XREADGROUP timeout must be strictly shorter than the socket timeout.
    await redis_manager.connect(
        socket_timeout=(settings.trace_worker_block_ms / 1000.0) + 10.0
    )

    worker = TraceWorker(
        settings=settings,
        db_manager=db_manager,
        redis_manager=redis_manager,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:
            # Windows fallback relies on KeyboardInterrupt
            pass

    try:
        await worker.run_forever()
    except (KeyboardInterrupt, asyncio.CancelledError):
        worker.request_stop()
    finally:
        await redis_manager.close()
        await db_manager.close()
        logger.info("Trace worker shutdown complete.")


if __name__ == "__main__":
    asyncio.run(main())
