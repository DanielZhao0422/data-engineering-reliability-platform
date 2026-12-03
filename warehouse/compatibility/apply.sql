-- Run in the scratch dataset with query parameter inject_failure (BOOL).
BEGIN TRANSACTION;

CREATE TEMP TABLE changes AS
SELECT incoming.*, current.value_numeric AS old_value
FROM smoke_input AS incoming
LEFT JOIN smoke_current AS current USING (observation_key)
WHERE current.observation_key IS NULL
   OR current.value_numeric IS DISTINCT FROM incoming.value_numeric;

MERGE smoke_current AS current
USING changes AS incoming
ON current.observation_key = incoming.observation_key
WHEN MATCHED THEN UPDATE SET
  value_text = incoming.value_text,
  value_numeric = incoming.value_numeric
WHEN NOT MATCHED THEN INSERT (observation_key, observation_time, value_text, value_numeric)
  VALUES (incoming.observation_key, incoming.observation_time, incoming.value_text,
          incoming.value_numeric);

INSERT INTO smoke_revisions (observation_key, old_value, new_value)
SELECT observation_key, old_value, value_numeric
FROM changes
WHERE old_value IS NOT NULL;

SELECT IF(@inject_failure, ERROR('Synthetic rollback injection after both writes'), 'ok')
  AS transaction_probe;

COMMIT TRANSACTION;
