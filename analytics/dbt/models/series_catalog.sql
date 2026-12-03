select c.candidate_id, c.generation, c.roster_sha,
       s.source_system, s.series_id, s.location_id, s.station_name, s.huc8,
       s.parameter_code, s.statistic_id, s.unit
from {{ source('frozen', 'series') }} s
cross join {{ source('frozen', 'context') }} c
