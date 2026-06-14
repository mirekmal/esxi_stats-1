# Changelog

## 0.9.0

- Discover new virtual machines without reloading the integration.
- Remove VM devices after they are omitted from three consecutive successful
  inventory polls.
- Continue inventory polling when no VM entities currently exist.
- Add native memory-used percentage, active-memory percentage, and formatted
  uptime sensors.
- Preserve existing entity unique IDs and device identifiers for upgrades from
  version 0.8.0.
