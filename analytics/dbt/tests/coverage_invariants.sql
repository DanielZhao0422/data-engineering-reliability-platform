select * from {{ ref('discharge_daily') }}
where window_start >= window_end or queried_seconds < 0 or queried_seconds > window_seconds
   or expected_slots < 0 or expected_slots > 96
   or queried_slots < 0 or missing_queried_slots < 0 or valid_queried_slots < 0
   or expected_slots <> queried_slots + unqueried_slots or unqueried_slots < 0
   or missing_queried_slots + valid_queried_slots > queried_slots
   or queried_valid_fraction is distinct from
       valid_queried_slots::numeric / nullif(queried_slots, 0)
   or (queried_seconds = 0 and queried_slots <> 0)
