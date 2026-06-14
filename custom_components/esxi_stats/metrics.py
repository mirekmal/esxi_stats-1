"""Derived resource metrics for ESXi Stats."""

import hashlib


def percentage(value, total):
    """Return a percentage for numeric values, otherwise n/a."""
    if not isinstance(value, (int, float)) or not isinstance(total, (int, float)):
        return "n/a"
    if total <= 0:
        return "n/a"
    return round((value / total) * 100, 2)


def format_uptime(hours):
    """Return a compact human-readable uptime."""
    if not isinstance(hours, (int, float)):
        return "n/a"

    total_minutes = round(hours * 60)
    days, remaining_minutes = divmod(total_minutes, 24 * 60)
    whole_hours, minutes = divmod(remaining_minutes, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if whole_hours or days:
        parts.append(f"{whole_hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


def resource_overhead(total, values, precision=2):
    """Return the non-negative difference between a total and its parts."""
    if not isinstance(total, (int, float)):
        return "n/a"

    used_by_parts = sum(
        value for value in values if isinstance(value, (int, float))
    )
    return round(max(total - used_by_parts, 0), precision)


def vm_display_color(identifier):
    """Return a stable identity color derived from a VM UUID or name."""
    digest = hashlib.sha256(str(identifier).encode("utf-8")).digest()
    hue = int.from_bytes(digest[:2], "big") % 360
    return f"hsl({hue}, 72%, 52%)"
