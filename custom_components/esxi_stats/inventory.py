"""Inventory reconciliation helpers for ESXi Stats."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class InventoryChanges:
    """Changes detected during a successful inventory refresh."""

    added: frozenset[str]
    removed: frozenset[str]


class VMInventoryTracker:
    """Track VM additions and confirmed removals across successful polls."""

    def __init__(self, known: set[str] | None = None, missing_limit: int = 3):
        """Initialize the tracker."""
        if missing_limit < 1:
            raise ValueError("missing_limit must be at least 1")

        self._known = set(known or set())
        self._missing_limit = missing_limit
        self._missing_counts: dict[str, int] = {}

    def reconcile(self, current: set[str]) -> InventoryChanges:
        """Reconcile a complete, successful VM inventory snapshot."""
        current = set(current)
        added = current - self._known
        removed: set[str] = set()

        self._known.update(added)

        for vm_name in current:
            self._missing_counts.pop(vm_name, None)

        for vm_name in self._known - current:
            missing_count = self._missing_counts.get(vm_name, 0) + 1
            if missing_count >= self._missing_limit:
                removed.add(vm_name)
                self._missing_counts.pop(vm_name, None)
            else:
                self._missing_counts[vm_name] = missing_count

        self._known.difference_update(removed)
        return InventoryChanges(frozenset(added), frozenset(removed))
