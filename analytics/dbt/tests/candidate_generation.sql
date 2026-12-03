with inventory as (
    {% for model in ['series_catalog', 'discharge_daily', 'series_freshness',
                     'revision_events', 'load_reliability'] %}
        select candidate_id, generation from {{ ref(model) }}
        {% if not loop.last %} union all {% endif %}
    {% endfor %}
)
select i.* from inventory i cross join {{ source('frozen', 'context') }} c
where (i.candidate_id, i.generation) is distinct from (c.candidate_id, c.generation)
   or c.contract <> 'water-analytics-v1'
union all
select null::uuid, null::bigint from {{ source('frozen', 'context') }}
having count(*) <> 1
