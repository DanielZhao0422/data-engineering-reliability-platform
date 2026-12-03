select f.*
from {{ ref('series_freshness') }} f
cross join {{ source('frozen', 'context') }} c
where f.as_of is distinct from c.as_of or f.event_age_seconds < 0
   or f.latest_valid_event > f.latest_event
   or f.event_age_seconds is distinct from extract(epoch from f.as_of - f.latest_event)
   or (f.checkpoint_anchor is null) <> (f.recurring_covered_until is null)
   or f.recurring_covered_until < f.checkpoint_anchor
