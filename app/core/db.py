"""Shared MongoDB connection lifecycle.

Maintains a single lazy-retrying PyMongo client used at startup/shutdown
and by incident memory persistence (with graceful offline fallback).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

from pymongo import DESCENDING, MongoClient

import app.config as cfg

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_client: MongoClient | None = None
_last_attempt: float = 0.0
_RETRY_COOLDOWN_S = 30.0


def _mask_uri(uri: str) -> str:
    if "@" in uri and "://" in uri:
        scheme, rest = uri.split("://", 1)
        _, host = rest.split("@", 1)
        return f"{scheme}://***:***@{host}"
    return uri


def get_incidents_collection(*, force_retry: bool = False):
    """Return the `incidents` collection, or None when MongoDB is unreachable."""
    global _client, _last_attempt
    with _lock:
        if _client is not None:
            return _client[cfg.MONGO_DATABASE]["incidents"]

        now = time.monotonic()
        if not force_retry and _last_attempt > 0 and (now - _last_attempt) < _RETRY_COOLDOWN_S:
            return None

        _last_attempt = now
        try:
            client = MongoClient(cfg.MONGO_URI, serverSelectionTimeoutMS=2500)
            client.admin.command("ping")
            col = client[cfg.MONGO_DATABASE]["incidents"]
            col.create_index([("created_at", DESCENDING)])
            col.create_index("fingerprint")
            col.create_index("incident_id", unique=True)
            _client = client
            logger.info("MongoDB connected  uri=%s  db=%s", _mask_uri(cfg.MONGO_URI), cfg.MONGO_DATABASE)
            return col
        except Exception as exc:
            logger.warning("MongoDB unavailable (%s) — using local JSON fallback", exc)
            _client = None
            return None


async def connect() -> None:
    """Connect MongoDB cleanly during FastAPI startup."""
    await asyncio.to_thread(get_incidents_collection, force_retry=True)


async def disconnect() -> None:
    """Close shared MongoDB client on shutdown."""
    global _client
    with _lock:
        if _client is not None:
            _client.close()
            _client = None
            logger.info("MongoDB disconnected")
