# AirWatch REST API

The REST API is a FastAPI app started by `airwatch run` unless `--no-api` is supplied. It binds to `api.host` and `api.port` from config.

Only `/health` works without a repository. Geofence and detection endpoints return `503` with `{"detail":"Repository is not configured"}` when `database.enabled` is false, no DSN is configured, or repository startup failed.

## `GET /health`

Returns API health and version. Does not require the database.

**Response 200**

```json
{
  "status": "ok",
  "version": "0.1.0",
  "time": "2026-06-25T06:00:00Z"
}
```

## `GET /geofences`

Lists geofences stored in PostgreSQL.

**Query params:** none.

**Response 200**

```json
[
  {
    "id": 1,
    "name": "Home",
    "kind": "radius",
    "center_lat": 47.61,
    "center_lon": -122.33,
    "radius_miles": 10.0,
    "polygon": []
  }
]
```

**Status codes:** `200`, `503`.

## `POST /geofences`

Creates a radius or polygon geofence in PostgreSQL.

**Radius request**

```json
{
  "name": "Home",
  "center_lat": 47.61,
  "center_lon": -122.33,
  "radius_miles": 10.0
}
```

**Polygon request**

```json
{
  "name": "SitePolygon",
  "polygon": [[47.70, -122.40], [47.72, -122.40], [47.72, -122.37]]
}
```

A request must define either `center_lat`, `center_lon`, and `radius_miles`, or a polygon with at least three `[lat, lon]` vertices, but not both.

**Response 201**

```json
{
  "id": 2,
  "name": "Home",
  "kind": "radius",
  "center_lat": 47.61,
  "center_lon": -122.33,
  "radius_miles": 10.0,
  "polygon": []
}
```

**Status codes:** `201`, `422` for validation errors, `503`.

## `DELETE /geofences/{id}`

Deletes a geofence by numeric ID.

**Response 204**

No body.

**Status codes:** `204`, `404` with `{"detail":"Geofence not found"}`, `503`.

## `GET /detections`

Lists recent detections from PostgreSQL.

**Query params**

| Param | Type | Default | Notes |
|---|---|---:|---|
| `type` | string | null | Filters `detection_type`. |
| `icao` | string | null | Filters aircraft ICAO hex. |
| `limit` | integer | `100` | Range 1-1000. |
| `since` | datetime | null | Filters detections where `last_seen >= since`. |

**Response 200**

```json
[
  {
    "id": 42,
    "detection_type": "unknown_aircraft",
    "icao": "a0b999",
    "confidence": 66,
    "first_seen": "2026-06-25T06:00:00Z",
    "last_seen": "2026-06-25T06:00:00Z",
    "geofence_name": "Home",
    "callsign": null,
    "registration": null,
    "latitude": 47.58272,
    "longitude": -122.44089,
    "altitude_ft": 17500,
    "title": "❔ Unknown aircraft",
    "summary": "a0b999 is active in Home with missing registration, callsign.",
    "metadata": {"missing_fields": ["registration", "callsign"]}
  }
]
```

**Status codes:** `200`, `422` for invalid query params, `503`.

## `GET /detections/{id}`

Fetches one detection by numeric ID.

**Response 200**

```json
{
  "id": 42,
  "detection_type": "unknown_aircraft",
  "icao": "a0b999",
  "confidence": 66,
  "first_seen": "2026-06-25T06:00:00Z",
  "last_seen": "2026-06-25T06:00:00Z",
  "geofence_name": "Home",
  "callsign": null,
  "registration": null,
  "latitude": 47.58272,
  "longitude": -122.44089,
  "altitude_ft": 17500,
  "title": "❔ Unknown aircraft",
  "summary": "a0b999 is active in Home with missing registration, callsign.",
  "metadata": {"missing_fields": ["registration", "callsign"]}
}
```

**Status codes:** `200`, `404` with `{"detail":"Detection not found"}`, `422` for invalid ID, `503`.
