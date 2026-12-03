{% macro receipt_count(key, alias) -%}
    sum(coalesce((r.counts ->> '{{ key }}')::bigint, 0)) as {{ alias }}
{%- endmacro %}
