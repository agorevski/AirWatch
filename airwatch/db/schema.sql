-- Idempotent PostgreSQL schema for AirWatch. TimescaleDB hypertables are used when available.
-- Databases created by older versions keep their unused PostGIS geom columns.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb') THEN
        BEGIN
            EXECUTE 'CREATE EXTENSION IF NOT EXISTS timescaledb';
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'TimescaleDB extension could not be enabled: %', SQLERRM;
        END;
    ELSE
        RAISE NOTICE 'TimescaleDB extension is not available; aircraft_tracks will remain a plain table.';
    END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS detections (
    id bigserial PRIMARY KEY,
    aircraft_icao text,
    detection_type text,
    confidence int,
    first_seen timestamptz,
    last_seen timestamptz,
    geofence_name text,
    callsign text,
    registration text,
    lat double precision,
    lon double precision,
    altitude_ft int,
    title text,
    summary text,
    metadata_json jsonb,
    created_at timestamptz DEFAULT now()
);

-- Leave existing rows unkeyed: historical duplicates must not prevent upgrades.
ALTER TABLE detections ADD COLUMN IF NOT EXISTS write_key bytea;
CREATE UNIQUE INDEX IF NOT EXISTS detections_write_key_idx ON detections (write_key);
CREATE INDEX IF NOT EXISTS detections_detection_type_idx ON detections (detection_type);
-- Matches the ORDER BY in Repository.get_detections.
CREATE INDEX IF NOT EXISTS detections_last_seen_id_idx
    ON detections (last_seen DESC NULLS LAST, id DESC);
CREATE INDEX IF NOT EXISTS detections_icao_last_seen_idx ON detections (aircraft_icao, last_seen DESC);
-- Superseded by the two indexes above; present in databases created by older versions.
DROP INDEX IF EXISTS detections_last_seen_idx;
DROP INDEX IF EXISTS detections_aircraft_icao_idx;

CREATE TABLE IF NOT EXISTS aircraft_tracks (
    id bigserial,
    icao text,
    callsign text,
    registration text,
    lat double precision,
    lon double precision,
    altitude_ft int,
    ground_speed double precision,
    heading double precision,
    vertical_rate int,
    "timestamp" timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS geofences (
    id bigserial PRIMARY KEY,
    name text UNIQUE,
    kind text,
    center_lat double precision,
    center_lon double precision,
    radius_miles double precision,
    polygon jsonb,
    created_at timestamptz DEFAULT now()
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        EXECUTE $ts$
            SELECT create_hypertable('aircraft_tracks', 'timestamp', if_not_exists => TRUE)
        $ts$;
    END IF;
EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'TimescaleDB hypertable setup skipped or failed: %', SQLERRM;
END;
$$;

-- Timescale requires the partition column in every unique index.
ALTER TABLE aircraft_tracks ADD COLUMN IF NOT EXISTS write_key bytea;
CREATE UNIQUE INDEX IF NOT EXISTS aircraft_tracks_write_key_idx
    ON aircraft_tracks (write_key, "timestamp");
CREATE INDEX IF NOT EXISTS aircraft_tracks_icao_timestamp_idx
    ON aircraft_tracks (icao, "timestamp" DESC);
-- Rows arrive in time order, so a tiny BRIN index is enough for retention deletes.
CREATE INDEX IF NOT EXISTS aircraft_tracks_timestamp_brin
    ON aircraft_tracks USING BRIN ("timestamp");
