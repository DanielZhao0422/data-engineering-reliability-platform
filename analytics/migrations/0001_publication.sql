CREATE SCHEMA analytics_release;

CREATE TABLE analytics_ops.candidate (
    candidate_id uuid PRIMARY KEY,
    contract text NOT NULL CHECK (contract = 'water-analytics-v1'),
    roster_sha text NOT NULL CHECK (roster_sha ~ '^[0-9a-f]{64}$'),
    generation bigint NOT NULL CHECK (generation >= 0),
    expected_release uuid,
    expected_epoch bigint NOT NULL CHECK (expected_epoch >= 0),
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    operations_start timestamptz NOT NULL,
    as_of timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'frozen'
        CHECK (state IN ('frozen','building','built','validated','rejected','abandoned','published')),
    frozen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    build_started_at timestamptz,
    build_finished_at timestamptz,
    validated_at timestamptz,
    project_sha text NOT NULL CHECK (project_sha ~ '^[0-9a-f]{64}$'),
    coverage_policy jsonb NOT NULL,
    checkpoint_signature jsonb NOT NULL,
    inputs jsonb NOT NULL,
    outputs jsonb,
    build_evidence jsonb,
    failure text,
    CHECK (window_start < window_end AND window_end <= as_of AND operations_start < as_of)
);

CREATE TABLE analytics_ops.release (
    release_id uuid PRIMARY KEY REFERENCES analytics_ops.candidate,
    published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    generation bigint NOT NULL CHECK (generation >= 0),
    contract text NOT NULL,
    roster_sha text NOT NULL,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    as_of timestamptz NOT NULL,
    coverage_policy jsonb NOT NULL,
    output_inventory jsonb NOT NULL
);

CREATE TABLE analytics_ops.release_row (
    release_id uuid NOT NULL REFERENCES analytics_ops.release,
    model text NOT NULL CHECK (model IN (
        'series_catalog','discharge_daily','series_freshness','revision_events','load_reliability'
    )),
    row_key jsonb NOT NULL CHECK (jsonb_typeof(row_key) = 'array'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (release_id, model, row_key)
);

CREATE TABLE analytics_ops.validated_row (
    candidate_id uuid NOT NULL REFERENCES analytics_ops.candidate,
    model text NOT NULL,
    row_key jsonb NOT NULL CHECK (jsonb_typeof(row_key) = 'array'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (candidate_id, model, row_key)
);

CREATE TABLE analytics_ops.publication (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    release_id uuid REFERENCES analytics_ops.release,
    epoch bigint NOT NULL DEFAULT 0 CHECK (epoch >= 0),
    highest_generation bigint NOT NULL DEFAULT 0 CHECK (highest_generation >= 0),
    published_through timestamptz
);
INSERT INTO analytics_ops.publication DEFAULT VALUES;

CREATE TABLE analytics_ops.publication_receipt (
    operation_id uuid PRIMARY KEY,
    action text NOT NULL CHECK (action IN ('publish','rollback')),
    release_id uuid NOT NULL REFERENCES analytics_ops.release,
    previous_release_id uuid REFERENCES analytics_ops.release,
    expected_epoch bigint NOT NULL,
    resulting_epoch bigint NOT NULL UNIQUE CHECK (resulting_epoch = expected_epoch + 1),
    generation bigint NOT NULL,
    highest_generation bigint NOT NULL CHECK (highest_generation >= generation),
    published_through timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE VIEW analytics_release.current_release AS
SELECT r.release_id, r.published_at, r.generation, r.contract, r.roster_sha,
       r.window_start, r.window_end, r.as_of, r.coverage_policy, p.epoch, p.highest_generation,
       p.published_through
FROM analytics_ops.publication p JOIN analytics_ops.release r USING (release_id);
CREATE VIEW analytics_release.releases AS SELECT * FROM analytics_ops.release;
CREATE VIEW analytics_release.rows AS SELECT * FROM analytics_ops.release_row;

GRANT USAGE ON SCHEMA water, water_ops TO water_freeze, water_publish;
GRANT SELECT ON water.current_observations, water.series_metadata, water.observation_version,
    water.load_outcomes, water_ops.execution, water_ops.absence, water_ops.lineage,
    water_ops.raw_page TO water_freeze;
GRANT SELECT ON water_ops.receipt, water_ops.checkpoint TO water_freeze, water_publish;
GRANT USAGE ON SCHEMA analytics_ops TO water_freeze, water_publish;
GRANT SELECT, INSERT ON analytics_ops.candidate TO water_freeze;
GRANT SELECT ON analytics_ops.publication TO water_freeze;
GRANT SELECT ON analytics_ops.candidate TO water_publish;
GRANT UPDATE (state, build_started_at, build_finished_at, validated_at, build_evidence, outputs, failure)
    ON analytics_ops.candidate TO water_publish;
GRANT SELECT, INSERT ON analytics_ops.release, analytics_ops.release_row,
    analytics_ops.publication_receipt, analytics_ops.validated_row TO water_publish;
GRANT DELETE ON analytics_ops.validated_row TO water_publish;
GRANT SELECT, UPDATE ON analytics_ops.publication TO water_publish;
GRANT USAGE ON SCHEMA analytics_release TO water_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics_release TO water_reader;
