with committed as (
    select (r.recorded_at at time zone 'UTC')::date as day_utc, count(*) as committed_loads,
        count(*) filter (where r.records = 0) as empty_loads,
        count(*) filter (where r.checkpoint_after > r.checkpoint_before) as coverage_advances,
        {{ receipt_count('initial', 'inserted') }},
        {{ receipt_count('revision', 'revisions') }},
        {{ receipt_count('refresh', 'refreshes') }},
        {{ receipt_count('unchanged', 'unchanged') }},
        {{ receipt_count('stale', 'stale') }},
        {{ receipt_count('suspected', 'suspected') }},
        {{ receipt_count('corroborated', 'withdrawn') }},
        {{ receipt_count('reappearance', 'reappeared') }}
    from {{ source('frozen', 'receipts') }} r cross join {{ source('frozen', 'context') }} c
    where r.recorded_at >= c.operations_start and r.recorded_at < c.as_of
    group by 1
), attempted as (
    select (finished_at at time zone 'UTC')::date as day_utc, count(*) as attempts,
           count(*) filter (where disposition = 'applied') as applied_attempts,
           count(*) filter (where disposition = 'replayed') as receipt_reuses,
           count(*) filter (where disposition = 'rejected') as rejected_attempts,
           count(*) filter (where disposition = 'busy') as busy_attempts,
           count(*) filter (where disposition = 'rolled_back') as rolled_back_attempts,
           count(*) filter (where disposition = 'commit_unknown') as unknown_attempts,
           count(*) filter (where unattributed) as unattributed_attempts,
           count(*) filter (where quarantined > 0) as quarantined_attempts,
           sum(conflicts) as conflicts, sum(quarantined) as quarantined_records,
           avg(extract(epoch from finished_at - started_at)) as mean_attempt_seconds
    from {{ source('frozen', 'attempts') }}
    group by 1
)
select c.candidate_id, c.generation, d.day_utc,
    {% for col in ['committed_loads', 'empty_loads', 'coverage_advances', 'inserted', 'revisions',
                    'refreshes', 'unchanged', 'stale', 'suspected', 'withdrawn', 'reappeared'] %}
        coalesce(r.{{ col }}, 0) as {{ col }},
    {% endfor %}
    {% for col in ['attempts', 'applied_attempts', 'receipt_reuses', 'rejected_attempts', 'busy_attempts',
                    'rolled_back_attempts', 'unknown_attempts', 'unattributed_attempts',
                    'quarantined_attempts', 'conflicts', 'quarantined_records'] %}
        coalesce(a.{{ col }}, 0) as {{ col }},
    {% endfor %}
    a.mean_attempt_seconds,
    (coalesce(a.rejected_attempts, 0) + coalesce(a.rolled_back_attempts, 0))::numeric
        / nullif(a.attempts, 0) as recorded_failure_fraction
from (select day_utc from committed union select day_utc from attempted) d
left join committed r using (day_utc)
left join attempted a using (day_utc)
cross join {{ source('frozen', 'context') }} c
