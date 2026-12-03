select *
from {{ ref('value_counts') }}
where observation_count <> 3
   or measured_count <> 2
   or zero_count <> 1
   or maximum is distinct from cast('{{ env_var("GATE_EXPECTED_MAX") }}' as numeric)
