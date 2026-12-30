-- Idempotent PostgreSQL/PostGIS/TimescaleDB schema for AirWatch.
-- Geometry columns and spatial functions require PostGIS; hypertables require TimescaleDB.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'postgis') THEN
        BEGIN
            EXECUTE 'CREATE EXTENSION IF NOT EXISTS postgis';
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'PostGIS extension could not be enabled: %', SQLERRM;
        END;
    ELSE
        RAISE NOTICE 'PostGIS extension is not available; geometry-backed tables will be skipped.';
    END IF;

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

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis') THEN
        EXECUTE $ddl$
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
                geom geometry(Point,4326),
                "timestamp" timestamptz NOT NULL
            )
        $ddl$;

        EXECUTE $ddl$
            CREATE TABLE IF NOT EXISTS geofences (
                id bigserial PRIMARY KEY,
                name text UNIQUE,
                kind text,
                center_lat double precision,
                center_lon double precision,
                radius_miles double precision,
                polygon jsonb,
                geom geometry(Geometry,4326),
                created_at timestamptz DEFAULT now()
            )
        $ddl$;
    ELSE
        RAISE NOTICE 'PostGIS is not enabled; skipped aircraft_tracks and geofences tables.';
    END IF;
END;
$$;

DO $$
BEGIN
    IF to_regclass('aircraft_tracks') IS NOT NULL
       AND EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        EXECUTE $ts$
            SELECT create_hypertable('aircraft_tracks', 'timestamp', if_not_exists => TRUE)
        $ts$;
    END IF;
EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'TimescaleDB hypertable setup skipped or failed: %', SQLERRM;
END;
$$;

DO $$
BEGIN
    IF to_regclass('aircraft_tracks') IS NOT NULL THEN
        -- Timescale requires the partition column in every unique index.
        ALTER TABLE aircraft_tracks ADD COLUMN IF NOT EXISTS write_key bytea;
        CREATE UNIQUE INDEX IF NOT EXISTS aircraft_tracks_write_key_idx
            ON aircraft_tracks (write_key, "timestamp");
        EXECUTE 'CREATE INDEX IF NOT EXISTS aircraft_tracks_icao_timestamp_idx ON aircraft_tracks (icao, "timestamp" DESC)';
        EXECUTE 'CREATE INDEX IF NOT EXISTS aircraft_tracks_geom_gix ON aircraft_tracks USING GIST (geom)';
    END IF;
END;
$$;
