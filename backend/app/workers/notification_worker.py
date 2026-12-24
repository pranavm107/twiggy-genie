from __future__ import annotations

import logging
import signal
import threading

from app.core.config import get_settings
from app.database.session import SessionLocal
from app.services.notification_outbox_service import process_pending_notifications

logger = logging.getLogger("twiggy.notification_worker")


def run_worker_once() -> dict[str, int]:
    """Run one bounded outbox polling batch using the runtime twiggy_app database role."""
    settings = get_settings()
    with SessionLocal() as db:
        return process_pending_notifications(
            db,
            batch_size=settings.outbox_batch_size,
            processing_timeout_seconds=settings.outbox_processing_timeout_seconds,
        )


def run_worker_loop(
    *,
    stop_event: threading.Event | None = None,
    max_iterations: int | None = None,
    poll_interval_seconds: float | None = None,
) -> int:
    """Poll the notification outbox until stop_event is set or max_iterations is reached."""
    settings = get_settings()
    event = stop_event or threading.Event()
    interval = (
        poll_interval_seconds
        if poll_interval_seconds is not None
        else settings.outbox_poll_interval_seconds
    )

    iterations = 0
    logger.info("Notification outbox worker started (poll_interval=%.2fs)", interval)
    while not event.is_set():
        try:
            stats = run_worker_once()
            if stats["claimed"] > 0:
                logger.info("Outbox batch processed: %s", stats)
        except Exception:
            logger.exception("Outbox worker iteration failed")

        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break

        event.wait(interval)

    logger.info("Notification outbox worker stopped gracefully after %d iterations", iterations)
    return iterations


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %d; initiating graceful shutdown", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    run_worker_loop(stop_event=stop_event)


if __name__ == "__main__":
    main()
