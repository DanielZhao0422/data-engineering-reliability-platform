select release_id, count(*) as observation_count, count(measurement) as measured_count,
       count(*) filter (where measurement = 0) as zero_count,
       max(measurement) as maximum
from {{ ref('observed_values') }}
group by release_id
