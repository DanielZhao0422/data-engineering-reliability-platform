CREATE SCHEMA water;

CREATE DOMAIN water_ops.sha256 AS text CHECK (VALUE ~ '^[a-f0-9]{64}$');

CREATE TABLE water.location (
    source_system text NOT NULL CHECK (source_system = 'usgs'),
    location_id text NOT NULL,
    PRIMARY KEY (source_system, location_id)
);

CREATE TABLE water.series (
    source_system text NOT NULL,
    series_id text NOT NULL,
    location_id text NOT NULL,
    parameter_code text NOT NULL CHECK (parameter_code = '00060'),
    statistic_id text NOT NULL CHECK (statistic_id = '00011'),
    unit text NOT NULL CHECK (unit = 'ft^3/s'),
    PRIMARY KEY (source_system, series_id),
    FOREIGN KEY (source_system, location_id) REFERENCES water.location
);

CREATE TABLE water_ops.roster (
    roster_sha water_ops.sha256 PRIMARY KEY,
    execution_id text NOT NULL UNIQUE,
    location_body_sha water_ops.sha256 NOT NULL,
    series_body_sha water_ops.sha256 NOT NULL
);

CREATE TABLE water.roster_series (
    roster_sha water_ops.sha256 REFERENCES water_ops.roster,
    source_system text,
    series_id text,
    location_feature jsonb NOT NULL CHECK (jsonb_typeof(location_feature) = 'object'),
    series_feature jsonb NOT NULL CHECK (jsonb_typeof(series_feature) = 'object'),
    PRIMARY KEY (roster_sha, source_system, series_id),
    FOREIGN KEY (source_system, series_id) REFERENCES water.series
);

CREATE TABLE water_ops.execution (
    execution_id text PRIMARY KEY,
    roster_sha water_ops.sha256 NOT NULL REFERENCES water_ops.roster,
    UNIQUE (execution_id, roster_sha)
);

CREATE TABLE water_ops.attempt (
    attempt_id uuid PRIMARY KEY,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    disposition text NOT NULL CHECK (disposition IN (
        'applied', 'replayed', 'rejected', 'busy', 'rolled_back', 'commit_unknown'
    )),
    reason text NOT NULL,
    execution_id text,
    batch_id water_ops.sha256,
    manifest_sha water_ops.sha256,
    processing_id water_ops.sha256,
    receipt_id bigint,
    conflicts integer NOT NULL DEFAULT 0 CHECK (conflicts >= 0),
    quarantined integer NOT NULL DEFAULT 0 CHECK (quarantined >= 0)
);

CREATE TABLE water_ops.receipt (
    receipt_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    attempt_id uuid NOT NULL UNIQUE REFERENCES water_ops.attempt DEFERRABLE INITIALLY DEFERRED,
    roster_sha water_ops.sha256 NOT NULL,
    source_system text NOT NULL,
    series_id text NOT NULL,
    batch_id water_ops.sha256 NOT NULL,
    execution_id text NOT NULL,
    manifest_sha water_ops.sha256 NOT NULL UNIQUE,
    processing_id water_ops.sha256 NOT NULL UNIQUE,
    processing_sha water_ops.sha256 NOT NULL,
    observations_sha water_ops.sha256 NOT NULL,
    rejections_sha water_ops.sha256 NOT NULL CHECK (
        rejections_sha = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
    ),
    contract text NOT NULL CHECK (contract = 'usgs-continuous-acquisition-v1'),
    manifest_path text NOT NULL,
    reason text NOT NULL CHECK (reason IN (
        'pilot', 'roster-recent', 'roster-historical', 'bootstrap', 'recurring', 'recent', 'older', 'manual'
    )),
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    capture_started_at timestamptz NOT NULL,
    capture_completed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    records integer NOT NULL CHECK (records >= 0),
    processing_counts jsonb NOT NULL CHECK (
        jsonb_typeof(processing_counts) = 'object'
        AND (processing_counts->>'observations_accepted')::integer IS NOT DISTINCT FROM records
        AND (processing_counts->>'quarantine')::integer IS NOT DISTINCT FROM 0
    ),
    counts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(counts) = 'object'),
    checkpoint_before timestamptz,
    checkpoint_after timestamptz,
    UNIQUE (execution_id, batch_id),
    UNIQUE (receipt_id, source_system, series_id),
    FOREIGN KEY (roster_sha, source_system, series_id) REFERENCES water.roster_series,
    FOREIGN KEY (execution_id, roster_sha) REFERENCES water_ops.execution (execution_id, roster_sha),
    CHECK (window_start < window_end AND window_end - window_start <= interval '24 hours'),
    CHECK (window_end <= capture_started_at AND capture_started_at <= capture_completed_at),
    CHECK ((checkpoint_before IS NULL) = (checkpoint_after IS NULL)),
    CHECK (checkpoint_after >= checkpoint_before)
);

ALTER TABLE water_ops.attempt ADD FOREIGN KEY (receipt_id) REFERENCES water_ops.receipt;
ALTER TABLE water_ops.attempt ADD CHECK ((receipt_id IS NOT NULL) = (disposition IN ('applied', 'replayed')));
CREATE INDEX attempt_failures ON water_ops.attempt (finished_at DESC)
    WHERE disposition NOT IN ('applied', 'replayed');

CREATE TABLE water_ops.raw_page (
    receipt_id bigint REFERENCES water_ops.receipt,
    ordinal integer CHECK (ordinal > 0),
    request_ordinal integer NOT NULL CHECK (request_ordinal > 0),
    file_name text NOT NULL,
    body_sha water_ops.sha256 NOT NULL,
    response_bytes integer NOT NULL CHECK (response_bytes > 0),
    features integer NOT NULL CHECK (features >= 0),
    acquired_at timestamptz NOT NULL,
    source_response_at timestamptz,
    has_next boolean NOT NULL,
    PRIMARY KEY (receipt_id, ordinal),
    UNIQUE (receipt_id, request_ordinal),
    UNIQUE (receipt_id, body_sha)
);

CREATE TABLE water.observation_version (
    source_system text,
    series_id text,
    event_time timestamptz,
    version integer CHECK (version > 0),
    transition text NOT NULL CHECK (transition IN ('initial', 'revision', 'withdrawal', 'reappearance')),
    business_hash water_ops.sha256 NOT NULL,
    value_text text,
    measurement numeric,
    value_present boolean NOT NULL,
    approval_status text,
    qualifier text,
    method_category text,
    present_fields text[] NOT NULL,
    source_uuid uuid NOT NULL,
    source_modified_at timestamptz,
    acquired_at timestamptz NOT NULL,
    receipt_id bigint NOT NULL,
    content_receipt_id bigint NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (source_system, series_id, event_time, version),
    UNIQUE (source_system, series_id, event_time, receipt_id),
    FOREIGN KEY (receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    FOREIGN KEY (content_receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    CHECK ((version = 1) = (transition = 'initial')),
    CHECK ((transition = 'withdrawal') = (receipt_id <> content_receipt_id)),
    CHECK ((value_text IS NULL) = (measurement IS NULL)),
    CHECK (value_present = ('value' = ANY (present_fields))),
    CHECK (value_present OR measurement IS NULL),
    CHECK (measurement NOT IN ('NaN', 'Infinity', '-Infinity'))
);

CREATE TABLE water.observation (
    source_system text,
    series_id text,
    event_time timestamptz,
    version integer NOT NULL,
    state text NOT NULL CHECK (state IN ('present', 'suspected', 'withdrawn')),
    evidence_at timestamptz NOT NULL,
    evidence_receipt_id bigint NOT NULL,
    last_present_receipt_id bigint NOT NULL,
    suspected_receipt_id bigint,
    source_uuid uuid NOT NULL,
    value_text text,
    source_modified_at timestamptz,
    acquired_at timestamptz NOT NULL,
    PRIMARY KEY (source_system, series_id, event_time),
    FOREIGN KEY (source_system, series_id, event_time, version)
        REFERENCES water.observation_version DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (evidence_receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    FOREIGN KEY (last_present_receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    FOREIGN KEY (suspected_receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    CHECK ((state IN ('suspected', 'withdrawn')) = (suspected_receipt_id IS NOT NULL))
);

CREATE TABLE water.source_uuid (
    source_system text,
    source_uuid uuid,
    series_id text NOT NULL,
    event_time timestamptz NOT NULL,
    PRIMARY KEY (source_system, source_uuid),
    UNIQUE (source_system, source_uuid, series_id, event_time),
    FOREIGN KEY (source_system, series_id, event_time) REFERENCES water.observation
);

CREATE TABLE water_ops.lineage (
    receipt_id bigint,
    page integer,
    feature integer CHECK (feature > 0),
    source_system text NOT NULL,
    series_id text NOT NULL,
    event_time timestamptz NOT NULL,
    source_uuid uuid NOT NULL,
    representative boolean NOT NULL,
    source_fields jsonb NOT NULL,
    PRIMARY KEY (receipt_id, page, feature),
    FOREIGN KEY (receipt_id, page) REFERENCES water_ops.raw_page,
    FOREIGN KEY (receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    FOREIGN KEY (source_system, source_uuid, series_id, event_time) REFERENCES water.source_uuid
        (source_system, source_uuid, series_id, event_time)
);
CREATE UNIQUE INDEX lineage_representative
    ON water_ops.lineage (receipt_id, event_time) WHERE representative;

CREATE TABLE water_ops.absence (
    receipt_id bigint,
    source_system text,
    series_id text,
    event_time timestamptz,
    disposition text NOT NULL CHECK (disposition IN ('suspected', 'corroborated', 'still_absent', 'reappeared')),
    prior_suspicion_receipt_id bigint,
    PRIMARY KEY (receipt_id, source_system, series_id, event_time),
    FOREIGN KEY (source_system, series_id, event_time) REFERENCES water.observation,
    FOREIGN KEY (receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id),
    FOREIGN KEY (prior_suspicion_receipt_id, source_system, series_id) REFERENCES water_ops.receipt
        (receipt_id, source_system, series_id)
);

CREATE TABLE water_ops.quarantine (
    attempt_id uuid REFERENCES water_ops.attempt,
    ordinal integer CHECK (ordinal > 0),
    reason text NOT NULL,
    page integer NOT NULL CHECK (page > 0),
    feature integer NOT NULL CHECK (feature > 0),
    page_sha water_ops.sha256 NOT NULL,
    PRIMARY KEY (attempt_id, ordinal)
);

CREATE TABLE water_ops.checkpoint (
    roster_sha water_ops.sha256,
    source_system text,
    series_id text,
    anchor timestamptz NOT NULL,
    covered_until timestamptz NOT NULL CHECK (covered_until >= anchor),
    PRIMARY KEY (roster_sha, source_system, series_id),
    FOREIGN KEY (roster_sha, source_system, series_id) REFERENCES water.roster_series
);

CREATE INDEX receipt_coverage ON water_ops.receipt (roster_sha, source_system, series_id, window_start)
    INCLUDE (window_end) WHERE reason IN ('bootstrap', 'recurring');

CREATE VIEW water.current_observations AS
SELECT o.source_system, o.series_id, o.event_time, o.version, o.state,
       o.source_uuid, o.value_text, v.measurement, v.value_present, v.approval_status, v.qualifier,
       v.method_category, v.present_fields, v.business_hash, o.source_modified_at, o.acquired_at,
       o.evidence_at, o.evidence_receipt_id, o.last_present_receipt_id, s.location_id,
       s.parameter_code, s.statistic_id, s.unit
FROM water.observation o
JOIN water.observation_version v USING (source_system, series_id, event_time, version)
JOIN water.series s USING (source_system, series_id);

CREATE VIEW water.series_metadata AS
SELECT r.roster_sha, s.*, r.location_feature, r.series_feature
FROM water.roster_series r JOIN water.series s USING (source_system, series_id);

CREATE VIEW water.accepted_coverage AS
SELECT receipt_id, roster_sha, source_system, series_id, reason,
       tstzrange(window_start, window_end, '[)') AS event_window,
       capture_completed_at, recorded_at, records, processing_counts, counts, checkpoint_before,
       checkpoint_after
FROM water_ops.receipt;

CREATE VIEW water.load_outcomes AS
SELECT attempt_id, started_at, finished_at, disposition, reason, execution_id, batch_id,
       receipt_id, conflicts, quarantined
FROM water_ops.attempt;

GRANT USAGE ON SCHEMA water, water_ops TO water_ingest;
GRANT SELECT ON water.location, water.series, water.roster_series, water.observation,
    water.observation_version, water.source_uuid TO water_ingest;
GRANT INSERT ON water.location, water.series, water.roster_series, water.observation,
    water.observation_version, water.source_uuid TO water_ingest;
GRANT UPDATE ON water.observation TO water_ingest;
GRANT SELECT ON water_ops.roster, water_ops.execution, water_ops.receipt, water_ops.raw_page,
    water_ops.checkpoint TO water_ingest;
GRANT INSERT ON water_ops.roster, water_ops.execution, water_ops.receipt, water_ops.raw_page,
    water_ops.attempt, water_ops.lineage, water_ops.absence, water_ops.quarantine,
    water_ops.checkpoint TO water_ingest;
GRANT UPDATE (counts, checkpoint_before, checkpoint_after) ON water_ops.receipt TO water_ingest;
GRANT UPDATE (covered_until) ON water_ops.checkpoint TO water_ingest;
GRANT USAGE ON SEQUENCE water_ops.receipt_receipt_id_seq TO water_ingest;

GRANT USAGE ON SCHEMA water, water_ops TO water_analyst;
GRANT SELECT ON water.current_observations, water.observation_version, water.series_metadata,
    water.accepted_coverage, water.load_outcomes, water_ops.checkpoint TO water_analyst;
