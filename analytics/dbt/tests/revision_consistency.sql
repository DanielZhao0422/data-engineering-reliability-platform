with ordered as (
    select r.*, row_number() over key_order as expected_version
    from {{ ref('revision_events') }} r
    window key_order as (partition by source_system, series_id, event_time order by version)
)
select 'version_history' as failure from ordered
where version <> expected_version or (version = 1) <> (transition = 'initial')
   or (transition = 'withdrawal') <> (receipt_id <> content_receipt_id)
   or (transition <> 'revision' and (measurement_revision or value_presence_revision or reversion
                                     or signed_change is not null or absolute_change is not null))
   or absolute_change is distinct from abs(signed_change)
union all
select 'current_version' from {{ source('frozen', 'observations') }} o
left join ordered r using (source_system, series_id, event_time, version)
where r.version is null or (o.state = 'withdrawn') <> (r.transition = 'withdrawal')
