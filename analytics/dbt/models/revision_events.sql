with ordered as (
    select v.*,
        lag(measurement) over history as previous_measurement,
        lag(value_present) over history as previous_value_present,
        lag(approval_status) over history as previous_approval_status,
        min(version) over (partition by source_system, series_id, event_time, business_hash) as first_content_version
    from {{ source('frozen', 'versions') }} v
    window history as (partition by source_system, series_id, event_time order by version)
)
select c.candidate_id, c.generation, v.source_system, v.series_id, v.event_time, v.version, v.transition,
    v.measurement, v.value_present, v.previous_measurement, v.previous_value_present,
    v.approval_status, v.previous_approval_status,
    v.transition = 'revision' and v.measurement is distinct from v.previous_measurement
        as measurement_revision,
    v.transition = 'revision' and v.value_present is distinct from v.previous_value_present
        as value_presence_revision,
    case when v.transition = 'revision' and v.measurement is distinct from v.previous_measurement then
        case when v.previous_measurement is null then 'null_to_value'
             when v.measurement is null then 'value_to_null' else 'numeric_change' end
    end as measurement_change,
    case when v.transition = 'revision' then v.measurement - v.previous_measurement end as signed_change,
    case when v.transition = 'revision' then abs(v.measurement - v.previous_measurement) end as absolute_change,
    v.transition = 'revision' and v.previous_approval_status is not distinct from 'Provisional'
        and v.approval_status is not distinct from 'Approved' as provisional_to_approved,
    v.transition = 'revision' and v.first_content_version < v.version - 1 as reversion,
    v.recorded_at, v.source_modified_at, v.acquired_at,
    extract(epoch from v.recorded_at - v.event_time) as event_to_recorded_seconds,
    v.receipt_id, v.content_receipt_id
from ordered v cross join {{ source('frozen', 'context') }} c
