select release_id, observation_key, event_time, source_uuid, measurement
from {{ source('frozen', 'candidate_input') }}
where release_id = '{{ env_var("GATE_RELEASE") }}'
