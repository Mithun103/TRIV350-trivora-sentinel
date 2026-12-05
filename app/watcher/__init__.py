"""SRE Trigger Watcher package — deterministic + dynamic pod-by-pod wake-up gate."""

from app.watcher.engine import (
    evaluate_all_pods,
    initialize_watcher,
    reset_state,
    should_wake,
    split_snapshot_by_pod,
)
from app.watcher.models import TriggerSignal, WatcherResult
from app.watcher.parsers import derive_scope, extract_primary_target

__all__ = [
    "TriggerSignal",
    "WatcherResult",
    "derive_scope",
    "evaluate_all_pods",
    "extract_primary_target",
    "initialize_watcher",
    "reset_state",
    "should_wake",
    "split_snapshot_by_pod",
]
