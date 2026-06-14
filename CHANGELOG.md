# Changelog

## 0.9.2

- Add native available CPU and memory sensors so distribution charts can show
  the full host capacity instead of only consumed resources.
- Add a native datastore free-space entity alongside the compatible legacy
  datastore sensor.

## 0.9.1

- Add absolute per-VM CPU usage in GHz and host memory usage in GB.
- Add native CPU, memory, and datastore overhead sensors calculated as the
  non-negative difference between reported totals and VM consumption.
- Add a stable VM identity color to every native VM sensor for consistent
  dashboard charts and tile icons.
- Add native used-space and overhead entities for each datastore while keeping
  the existing datastore entity compatible.

## 0.9.0

- Discover new virtual machines without reloading the integration.
- Remove VM devices after they are omitted from three consecutive successful
  inventory polls.
- Continue inventory polling when no VM entities currently exist.
- Add native memory-used percentage, active-memory percentage, and formatted
  uptime sensors.
- Preserve existing entity unique IDs and device identifiers for upgrades from
  version 0.8.0.
