-- Run only in a separately authorized scratch dataset. Use the query job's default dataset.
CREATE TABLE smoke_input (
  observation_key STRING NOT NULL,
  observation_time TIMESTAMP NOT NULL,
  value_text STRING NOT NULL,
  value_numeric NUMERIC NOT NULL
);
CREATE TABLE smoke_current LIKE smoke_input;
CREATE TABLE smoke_revisions (
  observation_key STRING NOT NULL,
  old_value NUMERIC NOT NULL,
  new_value NUMERIC NOT NULL
);
