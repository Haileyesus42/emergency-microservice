"""Durable outbox worker for the emergency service."""

from __future__ import annotations

import logging
import sys
import time
import uuid

from .adapters import build_adapters
from .config import Settings, get_settings
from .db import init_db, make_engine, make_session_factory
from .workflow import process_pending

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("emergency.worker")


def run(settings: Settings, *, once: bool = False) -> None:
    engine = make_engine(settings)
    if settings.auto_create_tables:
        init_db(engine)
    session_factory = make_session_factory(engine)
    adapters = build_adapters(settings)
    worker_id = settings.worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    logger.info("Starting emergency outbox worker id=%s", worker_id)

    while True:
        processed = 0
        try:
            with session_factory() as session:
                processed = process_pending(
                    session,
                    settings=settings,
                    adapters=adapters,
                    worker_id=worker_id,
                )
        except Exception:
            logger.exception("Emergency outbox poll failed")
        if processed:
            logger.info("Processed %s outbox action(s)", processed)
        if once:
            return
        if processed == 0:
            time.sleep(settings.outbox_poll_seconds)


def main() -> None:
    run(get_settings(), once="--once" in sys.argv)


if __name__ == "__main__":
    main()
