"""The page store's nightly repair (page_sync.sweep): rewrites pages whose source changed outside the row
events (bulk deletes, restores, other processes) and drops pages whose source is gone. Held back by beat
while the context_page_store setting is off."""
from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="pages.sweep", bind=True)
def sweep_pages(self) -> dict:
    from backend.services import page_store, page_sync

    if not page_store.enabled():
        return {"skipped": "the page store is off"}
    result = page_sync.sweep()
    logger.info("page store sweep: %s", {k: v for k, v in result.items() if k != "stats"})
    return result
