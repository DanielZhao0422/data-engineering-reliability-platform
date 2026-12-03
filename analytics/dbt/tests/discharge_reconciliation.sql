with rows as (
    select d.series_id, d.day_utc, d.observation_count, d.valid_count, d.mean_discharge,
           d.min_discharge, d.max_discharge,
           (select count(*) from {{ source('frozen', 'observations') }} o
            where (o.source_system, o.series_id) = (d.source_system, d.series_id)
              and o.event_time >= d.window_start and o.event_time < d.window_end) as actual,
           d.present_count + d.suspected_count + d.withdrawn_count as classified,
           d.valid_count + d.missing_value_count + d.explicit_null_count as present_values,
           d.present_count, d.zero_count, d.provisional_count
    from {{ ref('discharge_daily') }} d
)
select * from rows
where observation_count <> actual or observation_count <> classified
   or present_values <> present_count or valid_count < 0
   or zero_count not between 0 and valid_count or provisional_count not between 0 and present_count
   or (valid_count = 0 and coalesce(mean_discharge, min_discharge, max_discharge) is not null)
   or (valid_count > 0 and (mean_discharge is null or min_discharge is null or max_discharge is null
                           or mean_discharge not between min_discharge and max_discharge))
