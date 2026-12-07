\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
COPY (
 SELECT b.manifest_path, b.manifest_sha, b.processing_sha, b.records, b.execution_id, b.batch_id,
 b.series_id, extract(epoch FROM b.window_start)::bigint, extract(epoch FROM b.window_end)::bigint,
 encode(sha256(convert_to(coalesce(string_agg(extract(epoch FROM l.event_time)::text,','
    ORDER BY l.event_time),''),'UTF8')),'hex')
 FROM water_ops.receipt b LEFT JOIN water_ops.lineage l ON b.receipt_id=l.receipt_id AND l.representative
 WHERE b.reason='bootstrap' AND b.roster_sha=(SELECT roster_sha FROM analytics_ops.release
 WHERE release_id='a83eef79-a36f-5471-9acc-69ec56f1c5ff')
 AND b.window_start >= '2026-09-04 00:00 UTC' AND b.window_end <= '2026-12-03 00:00 UTC'
 GROUP BY b.receipt_id ORDER BY b.receipt_id
) TO STDOUT WITH CSV;
ROLLBACK;
