"""The install counter's hourly tick (services/install_counter.count_now): sends the day's count once, when a
person turned counting on. Held back by beat while the install_counter_enabled setting is off."""
from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="install_counter.tick", bind=True)
def install_counter_tick(self) -> dict:
    from backend.services import install_counter

    result = install_counter.count_now()
    if result.get("code") not in (install_counter.OFF, install_counter.ALREADY_COUNTED):
        logger.info("install counter: %s", result.get("code"))
    return result
