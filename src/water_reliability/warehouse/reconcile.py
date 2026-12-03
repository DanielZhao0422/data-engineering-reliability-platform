"""Set-oriented SQL for one verified, admitted acquisition scope."""

STAGE_SQL = """
CREATE TEMP TABLE stage_observation (
    event_time timestamptz PRIMARY KEY,
    source_uuid uuid NOT NULL,
    value_text text,
    measurement numeric,
    value_present boolean NOT NULL,
    approval_status text,
    qualifier text,
    method_category text,
    present_fields text[] NOT NULL,
    business_hash water_ops.sha256 NOT NULL,
    source_modified_at timestamptz,
    acquired_at timestamptz NOT NULL,
    CHECK ((value_text IS NULL) = (measurement IS NULL)),
    CHECK (value_present = ('value' = ANY (present_fields))),
    CHECK (value_present OR measurement IS NULL),
    CHECK (measurement NOT IN ('NaN', 'Infinity', '-Infinity'))
) ON COMMIT DROP;
CREATE TEMP TABLE stage_source (
    event_time timestamptz NOT NULL REFERENCES stage_observation,
    page integer NOT NULL CHECK (page > 0),
    feature integer NOT NULL CHECK (feature > 0),
    source_uuid uuid NOT NULL,
    representative boolean NOT NULL,
    source_fields jsonb NOT NULL,
    PRIMARY KEY (page, feature)
) ON COMMIT DROP;
"""

STAGE_CHECK = """
SELECT
    (SELECT count(*) FROM pg_temp.stage_observation),
    (SELECT count(*) FROM pg_temp.stage_observation s
     CROSS JOIN pg_temp.load_scope a
     WHERE s.event_time < a.window_start OR s.event_time >= a.window_end
        OR s.acquired_at NOT BETWEEN a.capture_started_at AND a.capture_completed_at
        OR 1 <> (SELECT count(*) FROM pg_temp.stage_source p
                 WHERE p.event_time = s.event_time AND p.representative
                   AND p.source_uuid = s.source_uuid)),
    (SELECT count(*) FROM pg_temp.stage_source s
     CROSS JOIN pg_temp.load_scope a
     LEFT JOIN water_ops.raw_page p ON p.receipt_id = a.receipt_id AND p.ordinal = s.page
     WHERE p.ordinal IS NULL OR s.feature > p.features
        OR (s.source_fields->>'page_sha256') IS DISTINCT FROM p.body_sha),
    (SELECT count(*) FROM (
        SELECT s.source_uuid FROM pg_temp.stage_source s
        CROSS JOIN pg_temp.load_scope a
        LEFT JOIN water.source_uuid u ON u.source_system = a.source_system
            AND u.source_uuid = s.source_uuid
        GROUP BY s.source_uuid
        HAVING count(DISTINCT s.event_time) > 1
            OR bool_or((u.series_id, u.event_time) <> (a.series_id, s.event_time))
    ) conflicts)
"""

PRESENT_DECISIONS = """
CREATE TEMP TABLE present_decision ON COMMIT DROP AS
SELECT s.*, o.version AS prior_version, o.state AS prior_state, o.suspected_receipt_id,
       CASE
           WHEN o.event_time IS NULL THEN 'initial'
           WHEN a.capture_completed_at < o.evidence_at THEN 'stale'
           WHEN a.capture_completed_at = o.evidence_at THEN
               CASE WHEN o.state <> 'present' OR s.business_hash <> v.business_hash
                    THEN 'conflict' ELSE 'equal_capture' END
           WHEN o.state = 'withdrawn' THEN 'reappearance'
           WHEN s.business_hash <> v.business_hash THEN 'revision'
           WHEN (o.source_uuid, o.value_text, o.source_modified_at)
                IS DISTINCT FROM (s.source_uuid, s.value_text, s.source_modified_at) THEN 'refresh'
           ELSE 'unchanged'
       END AS decision
FROM pg_temp.stage_observation s
CROSS JOIN pg_temp.load_scope a
LEFT JOIN water.observation o ON o.source_system = a.source_system
    AND o.series_id = a.series_id AND o.event_time = s.event_time
LEFT JOIN water.observation_version v
    ON (v.source_system, v.series_id, v.event_time, v.version)
        = (o.source_system, o.series_id, o.event_time, o.version);
"""

ABSENCE_DECISIONS = """
CREATE TEMP TABLE absence_decision ON COMMIT DROP AS
SELECT o.*,
       CASE
           WHEN a.capture_completed_at = o.evidence_at THEN
               CASE WHEN o.state = 'present' THEN 'conflict' ELSE 'ignored' END
           WHEN o.state = 'present' THEN 'suspected'
           WHEN o.state = 'suspected' AND previous.roster_sha = a.roster_sha
                AND previous.window_start = a.window_start AND previous.window_end = a.window_end
                AND previous.execution_id <> a.execution_id
                AND a.capture_started_at >= previous.capture_completed_at + interval '1 hour'
                THEN 'corroborated'
           ELSE 'still_absent'
       END AS decision
FROM pg_temp.load_scope a
JOIN water.observation o USING (source_system, series_id)
LEFT JOIN water_ops.receipt previous ON previous.receipt_id = o.suspected_receipt_id
WHERE a.reason IN ('recent', 'older')
    AND o.event_time >= a.window_start AND o.event_time < a.window_end
    AND o.event_time >= a.capture_started_at - interval '2160 hours'
    AND o.evidence_at <= a.capture_completed_at
    AND NOT EXISTS (SELECT 1 FROM pg_temp.stage_observation s WHERE s.event_time = o.event_time);
"""

UPDATE_PRESENT = """
INSERT INTO water.observation (
    source_system, series_id, event_time, version, state, evidence_at, evidence_receipt_id,
    last_present_receipt_id, suspected_receipt_id, source_uuid, value_text, source_modified_at, acquired_at
)
SELECT a.source_system, a.series_id, s.event_time,
       coalesce(s.prior_version, 0) + (s.decision IN ('initial', 'revision', 'reappearance'))::int,
       'present', a.capture_completed_at, a.receipt_id, a.receipt_id, NULL,
       s.source_uuid, s.value_text, s.source_modified_at, s.acquired_at
FROM pg_temp.present_decision s CROSS JOIN pg_temp.load_scope a
WHERE s.decision NOT IN ('stale', 'equal_capture')
ON CONFLICT (source_system, series_id, event_time) DO UPDATE SET
    version = excluded.version, state = excluded.state, evidence_at = excluded.evidence_at,
    evidence_receipt_id = excluded.evidence_receipt_id,
    last_present_receipt_id = excluded.last_present_receipt_id, suspected_receipt_id = NULL,
    source_uuid = excluded.source_uuid, value_text = excluded.value_text,
    source_modified_at = excluded.source_modified_at, acquired_at = excluded.acquired_at;
"""

UPDATE_ABSENT = """
UPDATE water.observation o SET
    version = o.version + (s.decision = 'corroborated')::int,
    state = CASE s.decision WHEN 'suspected' THEN 'suspected'
                 WHEN 'corroborated' THEN 'withdrawn' ELSE o.state END,
    suspected_receipt_id = CASE WHEN s.decision = 'suspected' THEN a.receipt_id
                                ELSE o.suspected_receipt_id END,
    evidence_at = a.capture_completed_at,
    evidence_receipt_id = a.receipt_id
FROM pg_temp.absence_decision s CROSS JOIN pg_temp.load_scope a
WHERE (o.source_system, o.series_id, o.event_time) = (s.source_system, s.series_id, s.event_time)
  AND s.decision <> 'ignored';
"""

WRITE_VERSIONS = """
INSERT INTO water.observation_version (
    source_system, series_id, event_time, version, transition, business_hash, value_text,
    measurement, value_present, approval_status, qualifier, method_category, present_fields,
    source_uuid, source_modified_at, acquired_at, receipt_id, content_receipt_id
)
SELECT a.source_system, a.series_id, s.event_time, coalesce(s.prior_version, 0) + 1,
       s.decision, s.business_hash, s.value_text, s.measurement, s.value_present, s.approval_status,
       s.qualifier, s.method_category, s.present_fields, s.source_uuid, s.source_modified_at,
       s.acquired_at, a.receipt_id, a.receipt_id
FROM pg_temp.present_decision s CROSS JOIN pg_temp.load_scope a
WHERE s.decision IN ('initial', 'revision', 'reappearance')
UNION ALL
SELECT s.source_system, s.series_id, s.event_time, s.version + 1,
       'withdrawal', v.business_hash, s.value_text, v.measurement, v.value_present,
       v.approval_status, v.qualifier, v.method_category, v.present_fields, s.source_uuid,
       s.source_modified_at, s.acquired_at, a.receipt_id, s.last_present_receipt_id
FROM pg_temp.absence_decision s CROSS JOIN pg_temp.load_scope a
JOIN water.observation_version v ON (v.source_system, v.series_id, v.event_time, v.version)
    = (s.source_system, s.series_id, s.event_time, s.version)
WHERE s.decision = 'corroborated';
"""

WRITE_LINEAGE = """
INSERT INTO water.source_uuid (source_system, source_uuid, series_id, event_time)
SELECT DISTINCT a.source_system, s.source_uuid, a.series_id, s.event_time
FROM pg_temp.stage_source s CROSS JOIN pg_temp.load_scope a
ON CONFLICT (source_system, source_uuid) DO NOTHING;

INSERT INTO water_ops.lineage (receipt_id, page, feature, source_system, series_id,
                              event_time, source_uuid, representative, source_fields)
SELECT a.receipt_id, s.page, s.feature, a.source_system, a.series_id,
       s.event_time, s.source_uuid, s.representative, s.source_fields
FROM pg_temp.stage_source s CROSS JOIN pg_temp.load_scope a;

INSERT INTO water_ops.absence (receipt_id, source_system, series_id, event_time,
                               disposition, prior_suspicion_receipt_id)
SELECT a.receipt_id, s.source_system, s.series_id, s.event_time,
       s.decision, s.suspected_receipt_id
FROM pg_temp.absence_decision s CROSS JOIN pg_temp.load_scope a
WHERE s.decision IN ('suspected', 'corroborated', 'still_absent')
UNION ALL
SELECT a.receipt_id, a.source_system, a.series_id, s.event_time,
       'reappeared', s.suspected_receipt_id
FROM pg_temp.present_decision s CROSS JOIN pg_temp.load_scope a
WHERE s.prior_state IN ('withdrawn', 'suspected')
    AND s.decision NOT IN ('stale', 'equal_capture');
"""

COUNTS = """
SELECT decision, count(*) FROM (
    SELECT decision FROM pg_temp.present_decision
    UNION ALL
    SELECT decision FROM pg_temp.absence_decision WHERE decision <> 'ignored'
) decisions GROUP BY decision
"""
