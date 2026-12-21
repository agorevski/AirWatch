# AirWatch detectors

All detectors return `Detection` objects with confidence clamped to 0-100. If the aircraft is whitelisted, `build_detection()` reduces confidence to 55% of the detector score and marks metadata with `whitelisted: true`.

## `repeated_passes` — Repeated geofence passes

**Purpose:** find aircraft repeatedly entering a monitored geofence.

**Logic:** for every track point, calculate whether it is inside the geofence. Count transitions from outside to inside. Fire when crossings are at least `min_crossings`.

| Option | Default |
|---|---:|
| `min_crossings` | `3` |

**Confidence:** `55 + (crossings - min_crossings) * 15 + crossings * 5`, clamped to 0-100.

**Example alert:** `🔁 Repeated geofence passes — a0b004 entered Home 3 times over 90.0 minutes.`

## `circular_orbit` — Circular orbit

**Purpose:** identify compact circular orbits near a geofence.

**Logic:** requires at least 8 points. It fits a circle to local lat/lon coordinates, calculates radius, RMS residual, and accumulated angular coverage between successive points. Fire when radius, coverage, and residual meet thresholds.

| Option | Default |
|---|---:|
| `max_radius_miles` | `3.0` |
| `min_coverage_degrees` | `270.0` |
| `max_residual_miles` | `0.3` |

**Confidence:** `50 + coverage_score * 30 + residual_score * 20`, where coverage score caps at full coverage over 360° and residual score improves as residual approaches zero.

**Example alert:** `🌀 Circular orbit — a0b001 flew a compact orbit near Home with 300° of circular coverage.`

## `racetrack` — Racetrack pattern

**Purpose:** detect ISR-style reciprocal legs connected by turns.

**Logic:** requires at least 8 headings. It estimates a dominant reciprocal axis, labels headings close to either leg, compresses label changes into reversals, and estimates laps. Fire when laps, axis strength, leg balance, and labelled fraction meet minimum quality gates.

| Option | Default |
|---|---:|
| `min_laps` | `2` |
| `heading_tolerance_degrees` | `35.0` |

**Confidence:** `35 + lap_score * 25 + axis_strength * 20 + balance * 10 + labelled_fraction * 5 + turn_consistency * 5`.

**Example alert:** `🏁 Racetrack pattern — a0b002 completed about 2 racetrack laps near Home.`

## `hover` — Hovering aircraft

**Purpose:** detect sustained low-speed, tight-radius helicopter-style hovering.

**Logic:** requires at least 3 points. It finds contiguous low-speed segments (`ground_speed_kt < max_speed_kt`), searches for the longest window whose points remain within `radius_miles` of their centroid, and fires when duration is greater than `min_duration_minutes`.

| Option | Default |
|---|---:|
| `max_speed_kt` | `25.0` |
| `radius_miles` | `0.5` |
| `min_duration_minutes` | `20.0` |
| `lookback_minutes` | `None` (full track) |
| `max_observation_gap_seconds` | `None` |

For five-second feeds, set `lookback_minutes: 25` to bound the hover search to
the last 25 minutes of observations. This caps reported hover duration, not
retained history. It must exceed `min_duration_minutes`.

When set to a finite positive number, `max_observation_gap_seconds` splits
candidate runs at larger sampling gaps. The bound prevents an unobserved gap
from contributing duration; it does not prove continuous observation.

**Confidence:** `40 + duration_score * 35 + tightness_score * 15 + speed_score * 10`, where longer duration, smaller radius, and slower average speed raise confidence.

**Example alert:** `🚁 Hovering aircraft — a0b003 hovered near Home for 24.5 minutes.`

## `low_altitude` — Low-altitude loiter

**Purpose:** detect aircraft remaining low and slow near a geofence.

**Logic:** finds the longest contiguous run where altitude is below `max_altitude_ft` and ground speed is below `max_speed_kt`. Fire when the run has at least 2 points and duration is greater than `min_duration_minutes`.

| Option | Default |
|---|---:|
| `max_altitude_ft` | `2500.0` |
| `max_speed_kt` | `120.0` |
| `min_duration_minutes` | `15.0` |
| `max_observation_gap_seconds` | `None` |

When set to a finite positive number, `max_observation_gap_seconds` splits
candidate runs at larger sampling gaps. The bound prevents an unobserved gap
from contributing duration; it does not prove continuous observation.

**Confidence:** `45 + duration_score * 35 + altitude_score * 20`, where lower average altitude and longer duration increase confidence.

**Example alert:** `⬇️ Low-altitude loiter — a0b005 remained low and slow near Home for 20.0 minutes.`

## `long_dwell` — Long geofence dwell

**Purpose:** detect continuous presence inside a geofence.

**Logic:** finds the longest consecutive sequence of points inside the geofence. Fire when dwell duration meets at least one configured threshold tier.

| Option | Default |
|---|---:|
| `thresholds_minutes` | `[30, 60, 120]` |
| `max_observation_gap_seconds` | `None` |

When set to a finite positive number, `max_observation_gap_seconds` splits
candidate runs at larger sampling gaps. The bound prevents an unobserved gap
from contributing duration; it does not prove continuous observation.

**Confidence:** `50 + tier_index * 12 + overage_score`, where `tier_index` is 1-based and `overage_score` is capped at 15.

**Example alert:** `⏱️ Long geofence dwell — a0b005 dwelled inside Home for 62.0 minutes.`

## `night_activity` — Night activity

**Purpose:** alert on aircraft active inside a geofence during configured night hours.

**Logic:** selects points inside the geofence, then points whose UTC hour is inside
the configured night window. Offset-aware timestamps are converted to UTC; naive
timestamps are treated as UTC for compatibility. Fire when at least one
in-geofence point is during night hours.

| Setting | Default |
|---|---:|
| `night_hours.start` | `23:00` |
| `night_hours.end` | `05:00` |

**Confidence:** `30 + night_fraction * 45 + dwell_score * 25`, where `night_fraction` is the fraction of in-geofence points at night and `dwell_score` caps at 60 minutes.

**Example alert:** `🌙 Night activity — a0b999 was active in Home during night hours (100% of in-geofence points).`

## `unknown_aircraft` — Unknown aircraft

**Purpose:** flag in-geofence aircraft missing public identifiers.

**Logic:** selects in-geofence points. If registration and/or callsign is blank, fire with metadata listing missing fields.

| Option | Default |
|---|---:|
| none | n/a |

**Confidence:** base 65 when both registration and callsign are missing, otherwise 45; then add up to 10 points based on number of in-geofence points.

**Example alert:** `❔ Unknown aircraft — a0b999 is active in Home with missing registration, callsign.`
