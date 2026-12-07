\set ON_ERROR_STOP on
\pset format unaligned
\pset tuples_only on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SELECT roster_sha, window_start AS lo, window_end AS hi, release_id FROM analytics_ops.release
WHERE release_id = 'a83eef79-a36f-5471-9acc-69ec56f1c5ff' \gset
SELECT 'publication', row_to_json(p) FROM analytics_release.current_release p;
SELECT 'operation', row_to_json(p) FROM analytics_ops.publication_receipt p;
SELECT 'candidate', jsonb_build_object('id', candidate_id, 'state', state, 'project', project_sha,
 'inputs', inputs, 'outputs', outputs, 'build', build_evidence - 'path')
FROM analytics_ops.candidate WHERE candidate_id = :'release_id';
SELECT 'release_inventory', output_inventory FROM analytics_ops.release WHERE release_id = :'release_id';
SELECT 'release_rows', model, count(*) FROM analytics_ops.release_row WHERE release_id = :'release_id' GROUP BY model ORDER BY model;
SELECT 'sealed_rows_remaining', count(*) FROM analytics_ops.validated_row WHERE candidate_id = :'release_id';
SELECT 'warehouse_generation', max(receipt_id) FROM water_ops.receipt;
SELECT 'release_fingerprint', model, count(*), encode(sha256(convert_to(string_agg(h,'' ORDER BY h COLLATE "C"),'UTF8')),'hex')
FROM (SELECT model, encode(sha256(convert_to(payload::text,'UTF8')),'hex') h
 FROM analytics_ops.release_row WHERE release_id = :'release_id') hashes GROUP BY model ORDER BY model;
SELECT 'all_release_rows', r.release_id, r.window_start, r.window_end, m.model, count(m.row_key),
 encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE "C"),''),'UTF8')),'hex'),
 encode(sha256(convert_to(coalesce(string_agg(payload_hash,'' ORDER BY payload_hash COLLATE "C"),''),'UTF8')),'hex')
   = r.output_inventory->m.model->>'sha256' AS payload_matches_inventory
FROM analytics_ops.release r LEFT JOIN (
 SELECT release_id,model,row_key,encode(sha256(convert_to(jsonb_build_array(row_key,payload)::text,'UTF8')),'hex') h,
  encode(sha256(convert_to(payload::text,'UTF8')),'hex') payload_hash
 FROM analytics_ops.release_row
) m USING (release_id) GROUP BY r.release_id,r.window_start,r.window_end,m.model ORDER BY 2,5;
SELECT 'refresh_full_day_comparison', n.release_id,count(*),
 count(*) FILTER (WHERE (b.payload - 'candidate_id' - 'generation') IS DISTINCT FROM
                         (n.payload - 'candidate_id' - 'generation'))
FROM analytics_ops.release_row b JOIN analytics_ops.release_row n USING (model,row_key)
JOIN analytics_ops.release r ON n.release_id=r.release_id
WHERE b.release_id=:'release_id' AND n.release_id<>b.release_id AND b.model='discharge_daily'
 AND r.window_end=:'hi'::timestamptz+interval '1 hour'
 AND (b.payload->>'window_start')::timestamptz >= :'lo'::timestamptz+interval '1 day'
 AND (b.payload->>'window_end')::timestamptz <= :'hi'::timestamptz
GROUP BY n.release_id ORDER BY n.release_id;
SELECT format($query$
 SELECT 'candidate_fingerprint', %L, %L, count(*),
 encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE "C"),''),'UTF8')),'hex')
 FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h FROM %I.%I t) hashes
$query$, s.schema_name, item, schema_name, item)
FROM analytics_ops.candidate c
CROSS JOIN LATERAL (VALUES ('input_' || replace(c.candidate_id::text,'-',''),c.inputs),
 ('candidate_' || replace(c.candidate_id::text,'-',''),c.outputs)) s(schema_name,inventory)
CROSS JOIN LATERAL jsonb_object_keys(inventory) item
WHERE candidate_id = :'release_id' ORDER BY schema_name,item \gexec
SELECT 'storage', datname, pg_database_size(datname) FROM pg_database WHERE datname IN ('water_warehouse','water_airflow');
SELECT 'checkpoint', s.location_id, c.anchor, c.covered_until FROM water_ops.checkpoint c
JOIN water.series s USING (source_system,series_id) WHERE c.roster_sha = :'roster_sha' ORDER BY s.location_id;
WITH expected AS (
 SELECT series_id, day FROM water.roster_series CROSS JOIN LATERAL
 generate_series(:'lo'::timestamptz, :'hi'::timestamptz - interval '1 day', interval '1 day') g(day)
 WHERE roster_sha = :'roster_sha'
), scopes AS (
 SELECT series_id, window_start, count(*) AS receipts FROM water_ops.receipt
 WHERE roster_sha = :'roster_sha' AND reason = 'bootstrap' AND window_start >= :'lo' AND window_end <= :'hi'
 AND window_end = window_start + interval '1 day' GROUP BY 1,2
)
SELECT 'scopes', count(*) FILTER (WHERE day IS NOT NULL), count(*) FILTER (WHERE day IS NULL),
 count(*) FILTER (WHERE receipts IS NULL), count(*) FILTER (WHERE receipts > 1)
FROM expected FULL JOIN scopes ON expected.series_id = scopes.series_id AND day = window_start;
WITH receipts AS (
 SELECT * FROM water_ops.receipt WHERE roster_sha = :'roster_sha' AND reason = 'bootstrap'
 AND window_start >= :'lo' AND window_end <= :'hi'
), pages AS (
 SELECT p.* FROM water_ops.raw_page p JOIN receipts USING (receipt_id)
), lineage AS (
 SELECT l.* FROM water_ops.lineage l JOIN receipts USING (receipt_id)
), versions AS (
 SELECT v.* FROM water.observation_version v JOIN receipts USING (receipt_id)
)
SELECT 'historical_counts', (SELECT count(*) FROM receipts), (SELECT sum(records) FROM receipts),
 (SELECT count(*) FROM pages), (SELECT sum(response_bytes) FROM pages), (SELECT sum(features) FROM pages),
 (SELECT count(*) FROM lineage), (SELECT count(*) FROM lineage WHERE representative),
 (SELECT count(*) FROM versions), (SELECT count(*) FROM versions WHERE transition <> 'initial'),
 (SELECT count(*) FROM pages WHERE has_next),
 (SELECT sum((processing_counts->>'identical_duplicates')::int) FROM receipts);
SELECT 'requests', disposition,http_status,count(*),sum(response_bytes) FROM orchestration_ops.request GROUP BY 2,3 ORDER BY 2,3;
SELECT 'request_ledger', count(*), encode(sha256(convert_to(coalesce(string_agg(to_jsonb(q)::text,E'\n' ORDER BY request_id),''),'UTF8')),'hex')
FROM orchestration_ops.request q;
SELECT 'warehouse_states', state,count(*) FROM water.observation GROUP BY state ORDER BY state;
SELECT 'version_transitions', transition,count(*) FROM water.observation_version GROUP BY transition ORDER BY transition;
SELECT 'refresh_receipt', b.series_id,b.receipt_id,b.execution_id,b.manifest_sha,b.records,b.counts,
 count(a.attempt_id) FILTER (WHERE a.disposition='replayed')
FROM water_ops.receipt b LEFT JOIN water_ops.attempt a USING (receipt_id)
WHERE b.roster_sha = :'roster_sha' AND b.reason='recurring' AND b.window_start=:'hi'
 AND b.window_end=b.window_start+interval '1 hour' GROUP BY b.receipt_id ORDER BY b.series_id,b.receipt_id;
SELECT 'refresh_hour_grid',count(*) AS expected,count(o.event_time) AS matched,count(o.measurement) AS numeric
FROM water.roster_series r CROSS JOIN LATERAL
 generate_series(:'hi'::timestamptz, :'hi'::timestamptz+interval '45 min',interval '15 min') g(slot)
LEFT JOIN water.current_observations o ON (o.source_system,o.series_id,o.event_time)=(r.source_system,r.series_id,g.slot)
 AND o.state='present' WHERE r.roster_sha=:'roster_sha';
SELECT 'request_receipt_discrepancies', count(*) FROM water_ops.raw_page p JOIN water_ops.receipt b USING (receipt_id)
WHERE b.roster_sha = :'roster_sha' AND b.reason = 'bootstrap' AND 1 <> (
 SELECT count(*) FROM orchestration_ops.request q WHERE q.execution_id=b.execution_id AND q.disposition='response'
 AND q.http_status=200 AND q.response_bytes=p.response_bytes);
SELECT 'validation_ledger', q.execution_id,count(*),min(q.http_status),sum(q.response_bytes)
FROM orchestration_ops.request q WHERE EXISTS (
 SELECT FROM orchestration_ops.workflow w JOIN orchestration_ops.intent i USING (workflow_id)
 WHERE w.run_id='registered-key-v1' AND i.name LIKE 'verified:%' AND i.value->>'execution_id'=q.execution_id
) GROUP BY q.execution_id ORDER BY q.execution_id;
WITH grid AS (
 SELECT r.series_id, s.location_id, g.slot FROM water.roster_series r JOIN water.series s USING (source_system,series_id)
 CROSS JOIN LATERAL generate_series(:'lo'::timestamptz, :'hi'::timestamptz - interval '15 min', interval '15 min') g(slot)
 WHERE r.roster_sha = :'roster_sha'
), obs AS (
 SELECT o.* FROM water.current_observations o JOIN water.roster_series r USING (source_system,series_id)
 WHERE r.roster_sha = :'roster_sha' AND o.event_time >= :'lo' AND o.event_time < :'hi'
), compared AS (
 SELECT g.*, o.event_time, o.measurement FROM grid g LEFT JOIN obs o
 ON o.series_id=g.series_id AND o.event_time=g.slot AND o.state <> 'withdrawn'
), gaps AS (
 SELECT *, slot - row_number() OVER (PARTITION BY series_id ORDER BY slot)*interval '15 min' grp
 FROM compared WHERE event_time IS NULL
), daily AS (
 SELECT location_id, slot::date AS day,count(*) expected,count(event_time) matched,count(measurement) numeric_slots
 FROM compared GROUP BY 1,2
), summary AS (
 SELECT 'grid' AS label, jsonb_build_object('expected',count(*),'matched',count(event_time),'numeric',count(measurement),
 'off_grid',(SELECT count(*) FROM obs WHERE date_bin(interval '15 min',event_time,:'lo') <> event_time),
 'null_values',(SELECT count(*) FROM obs WHERE measurement IS NULL),'zeros',(SELECT count(*) FROM obs WHERE measurement=0),
 'duplicate_keys',(SELECT count(*) FROM (SELECT series_id,event_time FROM obs GROUP BY 1,2 HAVING count(*)>1) d)) AS value FROM compared
 UNION ALL SELECT 'station', jsonb_build_array(location_id,sum(expected),sum(matched),sum(numeric_slots)) FROM daily GROUP BY location_id
 UNION ALL SELECT 'day_exception', jsonb_build_array(location_id,day,expected,matched,numeric_slots) FROM daily WHERE numeric_slots<>expected
 UNION ALL SELECT 'gap',jsonb_build_array(location_id,min(slot),max(slot)+interval '15 min',count(*)) FROM gaps GROUP BY location_id,grp
)
SELECT label,value FROM summary ORDER BY label,value;
ROLLBACK;
