INSERT INTO revision (observation_key, event_time, batch, old_value, new_value)
SELECT s.observation_key, s.event_time, %(batch)s, o.measurement, s.measurement
FROM stage s JOIN observation o USING (observation_key, event_time)
WHERE s.capture > o.capture AND o.measurement IS DISTINCT FROM s.measurement;

INSERT INTO observation
SELECT * FROM stage
ON CONFLICT (observation_key, event_time) DO UPDATE
SET value_text = excluded.value_text,
    measurement = excluded.measurement,
    refreshed_at = excluded.refreshed_at,
    capture = excluded.capture
WHERE excluded.capture > observation.capture;
