with totals as (
    select coalesce(sum(attempts), 0) as attempts, coalesce(sum(committed_loads), 0) as committed
    from {{ ref('load_reliability') }}
)
select 'totals' as failure from totals
where attempts <> (select count(*) from {{ source('frozen', 'attempts') }})
   or committed <> (select count(*) from {{ source('frozen', 'receipts') }} r
                    cross join {{ source('frozen', 'context') }} c
                    where r.recorded_at >= c.operations_start and r.recorded_at < c.as_of)
union all
select 'classifications' from {{ ref('load_reliability') }}
where attempts <> applied_attempts + receipt_reuses + rejected_attempts + busy_attempts
                   + rolled_back_attempts + unknown_attempts
   or empty_loads > committed_loads or quarantined_attempts > rejected_attempts
   or recorded_failure_fraction is distinct from
      (rejected_attempts + rolled_back_attempts)::numeric / nullif(attempts, 0)
