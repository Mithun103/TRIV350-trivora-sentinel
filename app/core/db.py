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
_indexes_ready: set[str] = set()
_RETRY_COOLDOWN_S = 30.0


def _mask_uri(uri: str) -> str:
    if "@" in uri and "://" in uri:
        scheme, rest = uri.split("://", 1)
        _, host = rest.split("@", 1)
        return f"{scheme}://***:***@{host}"
    return uri


def _get_database(*, force_retry: bool = False):
    """Return the configured MongoDB database handle, or None when unreachable."""
    global _client, _last_attempt
    if _client is not None:
        return _client[cfg.MONGO_DATABASE]

    now = time.monotonic()
    if not force_retry and _last_attempt > 0 and (now - _last_attempt) < _RETRY_COOLDOWN_S:
        return None

    _last_attempt = now
    try:
        client = MongoClient(cfg.MONGO_URI, serverSelectionTimeoutMS=2500)
        client.admin.command("ping")
        _client = client
        logger.info("MongoDB connected  uri=%s  db=%s", _mask_uri(cfg.MONGO_URI), cfg.MONGO_DATABASE)
        return _client[cfg.MONGO_DATABASE]
    except Exception as exc:
        logger.warning("MongoDB unavailable (%s) — using local fallback", exc)
        _client = None
        return None


def get_incidents_collection(*, force_retry: bool = False):
    """Return the `incidents` collection, or None when MongoDB is unreachable."""
    with _lock:
        db = _get_database(force_retry=force_retry)
        if db is None:
            return None
        col = db["incidents"]
        if "incidents" not in _indexes_ready:
            col.create_index([("created_at", DESCENDING)])
            col.create_index("fingerprint")
            col.create_index("incident_id", unique=True)
            _indexes_ready.add("incidents")
        return col


def get_runbooks_collection(*, force_retry: bool = False):
    """Return the `runbooks` collection for persistent Markdown runbooks, or None if unavailable."""
    with _lock:
        db = _get_database(force_retry=force_retry)
        if db is None:
            return None
        col = db["runbooks"]
        if "runbooks" not in _indexes_ready:
            col.create_index("runbook_id", unique=True)
            col.create_index("filename", unique=True)
            col.create_index([("created_at", DESCENDING)])
            _indexes_ready.add("runbooks")
        return col


async def connect() -> None:
    """Connect MongoDB cleanly during FastAPI startup."""
    await asyncio.to_thread(get_incidents_collection, force_retry=True)
    await asyncio.to_thread(get_runbooks_collection, force_retry=False)


async def disconnect() -> None:
    """Close shared MongoDB client on shutdown."""
    global _client
    with _lock:
        if _client is not None:
            _client.close()
            _client = None
            _indexes_ready.clear()
            logger.info("MongoDB disconnected")
