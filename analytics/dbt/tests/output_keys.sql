{% set keys = {
    'series_catalog': 'source_system, series_id',
    'discharge_daily': 'source_system, series_id, day_utc',
    'series_freshness': 'source_system, series_id',
    'revision_events': 'source_system, series_id, event_time, version',
    'load_reliability': 'day_utc'
} %}
{% for model, key in keys.items() %}
    select '{{ model }}' as model, jsonb_build_array({{ key }}) as row_key
    from {{ ref(model) }}
    group by {{ key }}
    having count(*) <> 1
        {% for col in key.split(', ') %} or {{ col }} is null {% endfor %}
    {% if not loop.last %} union all {% endif %}
{% endfor %}
