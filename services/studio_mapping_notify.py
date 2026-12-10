"""Notify Studio that a learning space may have new knowledge to map.

The request carries only the course UUID. Studio's existing publication
matching worker performs the reconciliation and continues its own retries.
"""

import asyncio
import logging
import uuid

import httpx

from config import settings
from services.studio_config import reload_studio_config

logger = logging.getLogger(__name__)


async def notify_studio_course_changed(course_id: uuid.UUID) -> None:
    reload_studio_config()
    if not (settings.studio_integration_enabled and settings.studio_api_url
            and settings.studio_client_id and settings.studio_client_secret):
        return
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(
                settings.studio_api_url.rstrip("/") + "/api/integrations/v1/course-reconcile",
                auth=(settings.studio_client_id, settings.studio_client_secret),
                json={"courseId": str(course_id)},
            )
            response.raise_for_status()
    except (httpx.HTTPError, OSError):
        logger.warning("Studio course mapping refresh did not complete for %s; scheduled matching will retry", course_id)


def schedule_studio_course_mapping(course_id: uuid.UUID) -> None:
    if settings.studio_integration_enabled:
        asyncio.create_task(notify_studio_course_changed(course_id))
