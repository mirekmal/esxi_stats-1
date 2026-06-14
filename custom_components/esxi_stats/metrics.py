"""Derived VM metrics for ESXi Stats."""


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
