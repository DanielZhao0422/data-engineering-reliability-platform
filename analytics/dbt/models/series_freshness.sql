with samples as (
    select source_system, series_id, max(event_time) filter (where state = 'present') as latest_event,
        max(event_time) filter (where state = 'present' and measurement is not null) as latest_valid_event,
        max(acquired_at) filter (where state = 'present') as latest_acquired_at
    from {{ source('frozen', 'observations') }}
    group by source_system, series_id
), captured as (
    select r.source_system, r.series_id, max(r.capture_completed_at) as latest_capture_completed_at,
        max(r.recorded_at) as latest_warehouse_recorded_at
    from {{ source('frozen', 'receipts') }} r cross join {{ source('frozen', 'context') }} c
    where r.window_start < c.window_end and r.window_end > c.window_start
    group by r.source_system, r.series_id
)
select c.candidate_id, c.generation, s.source_system, s.series_id, c.as_of,
    samples.latest_event, samples.latest_valid_event, samples.latest_acquired_at,
    extract(epoch from c.as_of - samples.latest_event) as event_age_seconds,
    captured.latest_capture_completed_at, captured.latest_warehouse_recorded_at,
    p.anchor as checkpoint_anchor, p.covered_until as recurring_covered_until
from {{ ref('series_catalog') }} s
cross join {{ source('frozen', 'context') }} c
left join samples using (source_system, series_id)
left join captured using (source_system, series_id)
left join {{ source('frozen', 'checkpoints') }} p using (source_system, series_id)
