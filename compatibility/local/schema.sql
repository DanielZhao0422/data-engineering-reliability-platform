CREATE SCHEMA gate;
SET search_path TO gate, public;

CREATE TABLE receipt (
    batch text PRIMARY KEY,
    digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$'),
    capture integer NOT NULL UNIQUE CHECK (capture > 0)
);
CREATE TABLE observation (
    observation_key text NOT NULL,
    event_time timestamptz NOT NULL,
    source_uuid uuid NOT NULL UNIQUE,
    value_text text,
    measurement numeric,
    refreshed_at timestamptz NOT NULL,
    capture integer NOT NULL,
    PRIMARY KEY (observation_key, event_time),
    CHECK ((value_text IS NULL) = (measurement IS NULL)),
    CHECK (measurement NOT IN ('NaN', 'Infinity', '-Infinity'))
);
CREATE TABLE revision (
    observation_key text,
    event_time timestamptz,
    batch text REFERENCES receipt DEFERRABLE INITIALLY DEFERRED,
    old_value numeric,
    new_value numeric,
    PRIMARY KEY (observation_key, event_time, batch),
    FOREIGN KEY (observation_key, event_time) REFERENCES observation,
    CHECK (old_value IS DISTINCT FROM new_value)
);
CREATE TABLE acquisition (
    singleton boolean PRIMARY KEY CHECK (singleton),
    capture integer NOT NULL REFERENCES receipt(capture)
);
CREATE TABLE candidate (
    release_id text PRIMARY KEY,
    generation integer NOT NULL REFERENCES receipt(capture),
    quality_passed boolean NOT NULL DEFAULT false
);
CREATE TABLE candidate_input (
    release_id text REFERENCES candidate,
    LIKE observation,
    PRIMARY KEY (release_id, observation_key, event_time)
);
CREATE TABLE published (
    release_id text PRIMARY KEY REFERENCES candidate,
    published_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE publication (
    singleton boolean PRIMARY KEY CHECK (singleton),
    release_id text NOT NULL REFERENCES published
);
