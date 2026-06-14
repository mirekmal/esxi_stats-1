"""Tests for VM inventory reconciliation."""

import unittest
from pathlib import Path
import sys

sys.path.insert(
    0, str(Path(__file__).parents[1] / "custom_components" / "esxi_stats")
)

from inventory import VMInventoryTracker  # noqa: E402


class VMInventoryTrackerTests(unittest.TestCase):
    """Test VM inventory lifecycle behavior."""

    def test_adds_new_vms_immediately(self):
        """New VMs are reported on the first successful snapshot."""
        tracker = VMInventoryTracker()

        changes = tracker.reconcile({"vm_one", "vm_two"})

        self.assertEqual(changes.added, {"vm_one", "vm_two"})
        self.assertEqual(changes.removed, set())

    def test_removes_vm_after_three_missing_snapshots(self):
        """A VM is removed only after three consecutive successful misses."""
        tracker = VMInventoryTracker({"vm_one"})

        self.assertEqual(tracker.reconcile(set()).removed, set())
        self.assertEqual(tracker.reconcile(set()).removed, set())
        self.assertEqual(tracker.reconcile(set()).removed, {"vm_one"})

    def test_reappearance_resets_missing_count(self):
        """A temporary inventory omission does not remove a VM."""
        tracker = VMInventoryTracker({"vm_one"})

        tracker.reconcile(set())
        tracker.reconcile({"vm_one"})
        tracker.reconcile(set())
        tracker.reconcile(set())

        self.assertEqual(tracker.reconcile({"vm_one"}).removed, set())

    def test_rename_is_add_then_confirmed_remove(self):
        """A renamed VM appears immediately while its old name ages out."""
        tracker = VMInventoryTracker({"old_name"})

        first = tracker.reconcile({"new_name"})
        tracker.reconcile({"new_name"})
        third = tracker.reconcile({"new_name"})

        self.assertEqual(first.added, {"new_name"})
        self.assertEqual(first.removed, set())
        self.assertEqual(third.removed, {"old_name"})


if __name__ == "__main__":
    unittest.main()
