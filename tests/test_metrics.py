"""Tests for native dashboard metrics."""

import unittest
from pathlib import Path
import sys

sys.path.insert(
    0, str(Path(__file__).parents[1] / "custom_components" / "esxi_stats")
)

from metrics import format_uptime, percentage  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
