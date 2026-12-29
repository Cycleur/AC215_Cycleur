-- Daily totals for the Data Studio report, from the Google Analytics export (raw events, deleted after 60 days).
-- The totals hold counts only, no rider or browser ID, so they are kept.
-- Run this file once, and again after a change to it. A BigQuery scheduled query runs its last line every day.
-- Every run replaces the last 5 days, because Google adds late events for up to 3 days, and any later day not counted yet.
-- A rider is one analytics ID. Requests made by the tutorial are left out.

CREATE SCHEMA IF NOT EXISTS product_analytics OPTIONS (location = 'US', description = 'Daily totals without rider IDs, for the Data Studio report');

CREATE TABLE IF NOT EXISTS product_analytics.daily_riders (
  date DATE, active_riders INT64, new_riders INT64, returning_riders INT64, active_riders_28d INT64, median_active_minutes FLOAT64);
CREATE TABLE IF NOT EXISTS product_analytics.daily_routes (
  date DATE, mode STRING, outcome STRING, distance STRING, ride_type STRING, stops INT64, requests INT64);
CREATE TABLE IF NOT EXISTS product_analytics.daily_choices (date DATE, route_kind STRING, choices INT64);
CREATE TABLE IF NOT EXISTS product_analytics.daily_assistant (
  date DATE, riders INT64, questions INT64, answered INT64, thumbs_up INT64, thumbs_down INT64);
-- One row per day and step or feature, over the 28 days that end that day. Riders cannot be added up over days.
CREATE TABLE IF NOT EXISTS product_analytics.riders_28d (
  date DATE, kind STRING, position INT64, name STRING, riders INT64, active_riders INT64);
CREATE TABLE IF NOT EXISTS product_analytics.retention (cohort_date DATE, day_number INT64, new_riders INT64, returned_riders INT64);

CREATE OR REPLACE VIEW product_analytics.latest_28d AS
SELECT *, SAFE_DIVIDE(riders, active_riders) AS share FROM product_analytics.riders_28d
WHERE date = (SELECT MAX(date) FROM product_analytics.riders_28d);

CREATE OR REPLACE PROCEDURE product_analytics.update_daily_totals()
BEGIN
  DECLARE last_day, first_day DATE;

  CREATE TEMP TABLE events AS
  WITH raw AS (
    SELECT PARSE_DATE('%Y%m%d', event_date) AS date, event_name, user_pseudo_id, user_id, user_first_touch_timestamp,
      (SELECT AS STRUCT
        MAX(IF(key = 'page', value.string_value, NULL)) AS page,
        MAX(IF(key = 'feature', value.string_value, NULL)) AS feature,
        MAX(IF(key = 'mode', value.string_value, NULL)) AS mode,
        MAX(IF(key = 'outcome', value.string_value, NULL)) AS outcome,
        MAX(IF(key = 'distance', value.string_value, NULL)) AS distance,
        MAX(IF(key = 'ride_type', value.string_value, NULL)) AS ride_type,
        MAX(IF(key = 'route_kind', value.string_value, NULL)) AS route_kind,
        MAX(IF(key = 'rating', value.string_value, NULL)) AS rating,
        MAX(IF(key = 'stops', value.int_value, NULL)) AS stops,
        MAX(IF(key = 'seconds', value.int_value, NULL)) AS seconds,
        MAX(IF(key = 'in_tutorial', value.int_value, NULL)) AS in_tutorial
       FROM UNNEST(event_params)) AS p
    FROM `analytics_571263764.events_*`
    WHERE REGEXP_CONTAINS(_TABLE_SUFFIX, r'^\d{8}$'))
  -- Google's own first events of a browser can lack the analytics ID
  SELECT * EXCEPT (user_pseudo_id, user_id),
    COALESCE(user_id, MAX(user_id) OVER (PARTITION BY user_pseudo_id), user_pseudo_id) AS rider
  FROM raw;

  SET last_day = (SELECT MAX(date) FROM events);
  SET first_day = (SELECT LEAST(DATE_SUB(last_day, INTERVAL 4 DAY),
    IFNULL((SELECT DATE_ADD(MAX(date), INTERVAL 1 DAY) FROM product_analytics.daily_riders), DATE '2000-01-01')));
  -- days whose raw events are gone are never touched
  SET first_day = GREATEST(first_day, (SELECT MIN(date) FROM events));

  CREATE TEMP TABLE days AS SELECT date FROM UNNEST(GENERATE_DATE_ARRAY(first_day, last_day)) AS date;
  -- the first day also counts when its events have expired: the browser's cookie remembers it
  CREATE TEMP TABLE riders AS
  SELECT rider, LEAST(MIN(date), IFNULL(DATE(TIMESTAMP_MICROS(MIN(user_first_touch_timestamp)), 'America/New_York'), MIN(date))) AS first_date
  FROM events GROUP BY rider;

  BEGIN TRANSACTION;

  DELETE FROM product_analytics.daily_riders WHERE date BETWEEN first_day AND last_day;
  INSERT INTO product_analytics.daily_riders
  WITH per_day AS (
    SELECT date, rider, SUM(IF(event_name = 'page_engagement', p.seconds, 0)) / 60 AS minutes
    FROM events GROUP BY date, rider),
  one_day AS (
    SELECT date, COUNT(*) AS active, COUNTIF(first_date = date) AS fresh, COUNTIF(first_date < date) AS back, ANY_VALUE(median) AS median
    FROM (SELECT date, first_date, PERCENTILE_CONT(minutes, 0.5) OVER (PARTITION BY date) AS median FROM per_day JOIN riders USING (rider))
    GROUP BY date),
  four_weeks AS (
    SELECT d.date, COUNT(DISTINCT rider) AS active
    FROM days d JOIN per_day x ON x.date BETWEEN DATE_SUB(d.date, INTERVAL 27 DAY) AND d.date GROUP BY d.date)
  SELECT d.date, IFNULL(o.active, 0), IFNULL(o.fresh, 0), IFNULL(o.back, 0), IFNULL(w.active, 0), ROUND(o.median, 2)
  FROM days d LEFT JOIN one_day o USING (date) LEFT JOIN four_weeks w USING (date);

  DELETE FROM product_analytics.daily_routes WHERE date BETWEEN first_day AND last_day;
  INSERT INTO product_analytics.daily_routes
  SELECT date, p.mode, p.outcome, p.distance, p.ride_type, p.stops, COUNT(*)
  FROM events WHERE event_name = 'route_generate' AND IFNULL(p.in_tutorial, 0) = 0 AND date >= first_day
  GROUP BY 1, 2, 3, 4, 5, 6;

  DELETE FROM product_analytics.daily_choices WHERE date BETWEEN first_day AND last_day;
  INSERT INTO product_analytics.daily_choices
  SELECT date, p.route_kind, COUNT(*) FROM events WHERE event_name = 'route_choose' AND date >= first_day GROUP BY 1, 2;

  DELETE FROM product_analytics.daily_assistant WHERE date BETWEEN first_day AND last_day;
  INSERT INTO product_analytics.daily_assistant
  SELECT date, COUNT(DISTINCT IF(event_name = 'assistant_request', rider, NULL)), COUNTIF(event_name = 'assistant_request'),
    COUNTIF(event_name = 'assistant_request' AND p.outcome = 'success'), COUNTIF(p.rating = 'up'), COUNTIF(p.rating = 'down')
  FROM events WHERE event_name IN ('assistant_request', 'assistant_feedback') AND date >= first_day GROUP BY 1;

  DELETE FROM product_analytics.riders_28d WHERE date BETWEEN first_day AND last_day;
  INSERT INTO product_analytics.riders_28d
  WITH did AS (       -- what each rider did in the 28 days
    SELECT d.date, rider,
      LOGICAL_OR(event_name = 'page_view' AND p.page = 'map') AS map,
      LOGICAL_OR(event_name = 'route_generate' AND p.mode = 'shortest' AND p.outcome = 'success' AND IFNULL(p.in_tutorial, 0) = 0) AS shortest,
      LOGICAL_OR(event_name = 'route_generate' AND p.mode = 'scenic' AND p.outcome = 'success' AND IFNULL(p.in_tutorial, 0) = 0) AS scenic,
      LOGICAL_OR(event_name = 'route_choose') AS chose,
      LOGICAL_OR(event_name = 'route_generate' AND p.mode = 'refine' AND p.outcome = 'success' AND IFNULL(p.in_tutorial, 0) = 0) AS refined,
      LOGICAL_OR(event_name = 'assistant_request') AS asked,
      LOGICAL_OR(event_name = 'map_layer_change') AS layers,
      LOGICAL_OR(event_name = 'preference_update') AS preferences,
      ARRAY_AGG(DISTINCT p.feature IGNORE NULLS) AS features
    FROM days d JOIN events e ON e.date BETWEEN DATE_SUB(d.date, INTERVAL 27 DAY) AND d.date
    GROUP BY 1, 2),
  active AS (SELECT date, COUNT(*) AS n FROM did GROUP BY 1),
  steps AS (          -- a rider is at a step only if they also took the ones before it
    SELECT date, 'funnel' AS kind, s.position, s.name, COUNTIF(s.reached) AS riders
    FROM did, UNNEST([
      STRUCT(1 AS position, 'Opened the map' AS name, map AS reached),
      (2, 'Got a shortest route', map AND shortest),
      (3, 'Got scenic routes', map AND shortest AND scenic),
      (4, 'Chose a route', map AND shortest AND scenic AND chose)]) AS s
    GROUP BY 1, 2, 3, 4),
  used AS (
    SELECT date, rider, INITCAP(REPLACE(f, '_', ' '), '') AS name FROM did, UNNEST(features) AS f
    UNION ALL SELECT date, rider, s.name FROM did, UNNEST([
      STRUCT('Changed a route' AS name, refined AS yes), ('Ride Assistant', asked), ('Map layers', layers), ('Preferences', preferences)]) AS s
    WHERE s.yes)
  SELECT date, kind, position, name, riders, n FROM steps JOIN active USING (date)
  UNION ALL SELECT date, 'feature', NULL, name, COUNT(DISTINCT rider), ANY_VALUE(n) FROM used JOIN active USING (date) GROUP BY date, name;

  DELETE FROM product_analytics.retention WHERE DATE_ADD(cohort_date, INTERVAL day_number DAY) BETWEEN first_day AND last_day;
  INSERT INTO product_analytics.retention
  SELECT first_date, n, COUNT(*), COUNTIF(EXISTS (SELECT 1 FROM UNNEST(active_dates) AS a WHERE a = DATE_ADD(first_date, INTERVAL n DAY)))
  FROM (SELECT rider, first_date, ARRAY_AGG(DISTINCT date) AS active_dates FROM events JOIN riders USING (rider) GROUP BY 1, 2),
    UNNEST([1, 7, 30]) AS n
  WHERE DATE_ADD(first_date, INTERVAL n DAY) BETWEEN first_day AND last_day
    AND first_date >= (SELECT MIN(date) FROM events)
  GROUP BY 1, 2;

  COMMIT TRANSACTION;
EXCEPTION WHEN ERROR THEN
  -- keep yesterday's totals when a run fails, and let the scheduled query report the failure
  BEGIN
    ROLLBACK TRANSACTION;
  EXCEPTION WHEN ERROR THEN
    SELECT 'no transaction was open';
  END;
  RAISE USING MESSAGE = @@error.message;
END;

CALL product_analytics.update_daily_totals();
