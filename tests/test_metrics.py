"""Tests for native dashboard metrics."""

import unittest
from pathlib import Path
import sys

sys.path.insert(
    0, str(Path(__file__).parents[1] / "custom_components" / "esxi_stats")
)

from metrics import (  # noqa: E402
    format_uptime,
    percentage,
    resource_overhead,
    vm_display_color,
)


class VMMetricsTests(unittest.TestCase):
    """Test derived VM values exposed as native sensors."""

    def test_percentage(self):
        """Memory usage is expressed as a rounded percentage."""
        self.assertEqual(percentage(1024, 4096), 25.0)
        self.assertEqual(percentage(1000, 3072), 32.55)

    def test_percentage_rejects_unavailable_values(self):
        """Unavailable or invalid metrics remain unavailable."""
        self.assertEqual(percentage("n/a", 4096), "n/a")
        self.assertEqual(percentage(1024, 0), "n/a")

    def test_format_uptime(self):
        """Uptime is compact enough for a dashboard tile."""
        self.assertEqual(format_uptime(49.5), "2d 1h 30m")
        self.assertEqual(format_uptime(0), "0m")
        self.assertEqual(format_uptime("n/a"), "n/a")

    def test_resource_overhead(self):
        """Host overhead is the total minus numeric VM consumption."""
        self.assertEqual(resource_overhead(10.0, [2.5, 3.0, "n/a"]), 4.5)
        self.assertEqual(resource_overhead(1.0, [0.8, 0.4]), 0)
        self.assertEqual(resource_overhead("n/a", [1.0]), "n/a")

    def test_available_capacity(self):
        """The same difference helper represents unused host capacity."""
        self.assertEqual(resource_overhead(18.0, [8.0], precision=3), 10.0)
        self.assertEqual(resource_overhead(63.74, [37.33], precision=3), 26.41)

    def test_vm_display_color_is_stable(self):
        """A VM keeps one CSS color across every resource metric."""
        color = vm_display_color("vm-uuid-123")
        self.assertEqual(color, vm_display_color("vm-uuid-123"))
        self.assertRegex(color, r"^hsl\(\d{1,3}, 72%, 52%\)$")


if __name__ == "__main__":
    unittest.main()
