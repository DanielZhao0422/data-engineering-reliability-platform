CREATE TABLE orchestration_ops.quota (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    cooldown_until timestamptz
);
INSERT INTO orchestration_ops.quota DEFAULT VALUES;

CREATE TABLE orchestration_ops.request (
    request_id uuid PRIMARY KEY,
    execution_id text NOT NULL,
    reserved_at timestamptz NOT NULL,
    charged_at timestamptz,
    disposition text NOT NULL DEFAULT 'pending'
        CHECK (disposition IN ('pending', 'response', 'uncertain')),
    http_status integer CHECK (http_status BETWEEN 100 AND 599),
    response_bytes integer CHECK (response_bytes >= 0),
    CHECK ((charged_at IS NULL) = (disposition = 'pending'))
);
CREATE INDEX orchestration_request_charge ON orchestration_ops.request (charged_at);

CREATE TABLE orchestration_ops.workflow (
    workflow_id uuid PRIMARY KEY,
    dag_id text NOT NULL,
    run_id text NOT NULL,
    cutoff timestamptz NOT NULL,
    mode text NOT NULL CHECK (mode IN ('archive', 'fixture', 'live')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (dag_id, run_id)
);

CREATE TABLE orchestration_ops.intent (
    workflow_id uuid REFERENCES orchestration_ops.workflow,
    name text,
    value jsonb NOT NULL,
    PRIMARY KEY (workflow_id, name)
);

CREATE TABLE orchestration_ops.task_attempt (
    workflow_id uuid REFERENCES orchestration_ops.workflow,
    task text,
    try_number integer CHECK (try_number > 0),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'success', 'retryable', 'failed')),
    result jsonb,
    PRIMARY KEY (workflow_id, task, try_number)
);

GRANT USAGE ON SCHEMA orchestration_ops TO water_orchestrate;
GRANT SELECT, UPDATE (cooldown_until) ON orchestration_ops.quota TO water_orchestrate;
GRANT SELECT, INSERT, UPDATE (charged_at, disposition, http_status, response_bytes)
    ON orchestration_ops.request TO water_orchestrate;
GRANT SELECT, INSERT ON orchestration_ops.workflow, orchestration_ops.intent TO water_orchestrate;
GRANT SELECT, INSERT, UPDATE (finished_at, status, result)
    ON orchestration_ops.task_attempt TO water_orchestrate;
GRANT USAGE ON SCHEMA water, water_ops, analytics_ops, analytics_release TO water_orchestrate;
GRANT SELECT ON water.current_observations, water.accepted_coverage, water.load_outcomes,
    water_ops.checkpoint, water_ops.receipt TO water_orchestrate;
GRANT SELECT (candidate_id, state, failure, generation, build_started_at, build_finished_at, validated_at)
    ON analytics_ops.candidate TO water_orchestrate;
GRANT SELECT ON analytics_release.current_release TO water_orchestrate;
