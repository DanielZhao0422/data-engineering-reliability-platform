with days as (
    select c.candidate_id, c.generation, s.source_system, s.series_id, s.unit,
           (d.day_start at time zone 'UTC')::date as day_utc,
           greatest(d.day_start, c.window_start) as day_start,
           least(d.day_start + interval '24 hours', c.window_end) as day_end,
           d.day_start as utc_midnight
    from {{ ref('series_catalog') }} s
    cross join {{ source('frozen', 'context') }} c
    cross join lateral generate_series(
        date_trunc('day', c.window_start, 'UTC'), c.window_end, interval '24 hours'
    ) d(day_start)
    where d.day_start < c.window_end
), coverage as (
    select d.*, coalesce(r.ranges, '{}'::tstzmultirange) as ranges
    from days d
    cross join lateral (
        select range_agg(tstzrange(greatest(r.window_start, d.day_start),
            least(r.window_end, d.day_end), '[)')) as ranges
        from {{ source('frozen', 'receipts') }} r
        where (r.source_system, r.series_id) = (d.source_system, d.series_id)
            and r.window_start < d.day_end and r.window_end > d.day_start
    ) r
), slot_totals as (
    select d.source_system, d.series_id, d.day_utc,
        count(*) filter (where slot_at < d.day_end and slot_at >= d.day_start) as expected_slots,
        count(*) filter (where slot_at < d.day_end and slot_at >= d.day_start
                         and d.ranges @> slot_at) as queried_slots,
        count(*) filter (where slot_at < d.day_end and slot_at >= d.day_start
                         and d.ranges @> slot_at and o.event_time is null) as missing_queried_slots,
        count(*) filter (where slot_at < d.day_end and slot_at >= d.day_start
                         and d.ranges @> slot_at and o.state = 'present'
                         and o.measurement is not null) as valid_queried_slots
    from coverage d
    cross join lateral generate_series(
        d.utc_midnight, d.utc_midnight + interval '23 hours 45 minutes', interval '15 minutes'
    ) slots(slot_at)
    left join {{ source('frozen', 'observations') }} o
        on (o.source_system, o.series_id, o.event_time) = (d.source_system, d.series_id, slots.slot_at)
    group by d.source_system, d.series_id, d.day_utc
), observed as (
    select d.source_system, d.series_id, d.day_utc,
        count(o.event_time) as observation_count,
        count(*) filter (where o.state = 'present') as present_count,
        count(*) filter (where o.state = 'present' and o.measurement is not null) as valid_count,
        count(*) filter (where o.state = 'present' and o.measurement = 0) as zero_count,
        count(*) filter (where o.state = 'present' and not o.value_present) as missing_value_count,
        count(*) filter (where o.state = 'present' and o.value_present
                         and o.measurement is null) as explicit_null_count,
        count(*) filter (where o.state = 'present' and o.approval_status = 'Provisional') as provisional_count,
        count(*) filter (where o.state = 'suspected') as suspected_count,
        count(*) filter (where o.state = 'withdrawn') as withdrawn_count,
        min(o.measurement) filter (where o.state = 'present') as min_discharge,
        max(o.measurement) filter (where o.state = 'present') as max_discharge,
        avg(o.measurement) filter (where o.state = 'present') as mean_discharge
    from coverage d left join {{ source('frozen', 'observations') }} o
        on (o.source_system, o.series_id) = (d.source_system, d.series_id)
        and o.event_time >= d.day_start and o.event_time < d.day_end
    group by d.source_system, d.series_id, d.day_utc
)
select c.candidate_id, c.generation, c.source_system, c.series_id, c.day_utc, c.unit,
    c.day_start as window_start, c.day_end as window_end,
    extract(epoch from c.day_end - c.day_start) as window_seconds,
    coalesce((select sum(extract(epoch from upper(r) - lower(r))) from unnest(c.ranges) r), 0)
        as queried_seconds,
    s.expected_slots, s.queried_slots, s.expected_slots - s.queried_slots as unqueried_slots,
    s.missing_queried_slots, s.valid_queried_slots,
    s.valid_queried_slots::numeric / nullif(s.queried_slots, 0) as queried_valid_fraction,
    o.observation_count, o.present_count, o.valid_count, o.zero_count, o.missing_value_count,
    o.explicit_null_count, o.provisional_count, o.suspected_count, o.withdrawn_count,
    o.min_discharge, o.max_discharge, o.mean_discharge
from coverage c
join slot_totals s using (source_system, series_id, day_utc)
join observed o using (source_system, series_id, day_utc)
