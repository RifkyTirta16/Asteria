-- M9 production observation started 2027-01-01 08:03:18 UTC. PostgreSQL, aggregate only.
-- No result means no matching start. Missing retained ticks are not proof of downtime.
WITH launch AS (
  SELECT user_id, account_id, request_id, created_at AS started,
         created_at + interval '24 hours' AS deadline
  FROM automation_commands
  WHERE action = 'start' AND request_id LIKE 'm9-%'
    AND created_at >= timestamptz '2027-01-01 08:03:18+00'
    AND created_at <  timestamptz '2027-01-01 08:03:19+00'
), candles AS (
  SELECT generate_series(date_trunc('hour', started, 'UTC'),
                         least(now(), deadline) - interval '1 microsecond',
                         interval '1 hour') AS closed
  FROM launch
), journal AS (
  SELECT d.* FROM automation_decisions d JOIN launch l USING (user_id, account_id)
  WHERE d.created_at >= l.started
), ticks AS (
  SELECT symbol, recorded_at_utc AS ts,
         lag(recorded_at_utc) OVER (PARTITION BY symbol ORDER BY recorded_at_utc) AS previous
  FROM market_snapshots, launch
  WHERE source = 'm9_observe' AND recorded_at_utc >= started AND recorded_at_utc < deadline
)
SELECT now() AS checked, now() >= l.deadline AS elapsed_24h, s.state, s.mode,
       s.ai_enabled, a.kill_switch_active,
       (SELECT max(c.created_at) FROM automation_commands c
        WHERE c.account_id = l.account_id AND c.user_id = l.user_id
          AND c.action = 'pause' AND c.request_id = l.request_id || '-pause') AS paused_at,
       round(extract(epoch FROM now() - s.heartbeat_at)) AS heartbeat_age,
       (SELECT count(*) FROM ticks) AS snapshots,
       (SELECT count(DISTINCT symbol) FROM ticks) AS symbols,
       (SELECT min(ts) FROM ticks) AS first_tick,
       (SELECT max(ts) FROM ticks) AS last_tick,
       (SELECT round(max(extract(epoch FROM ts - previous))) FROM ticks) AS max_gap_sec,
       (SELECT count(*) FROM candles) AS expected_candles,
       (SELECT count(*) FROM journal) AS decisions,
       (SELECT count(*) FROM journal WHERE mode <> 'observe'
           OR symbol <> 'BTC' OR timeframe <> '1h') AS outside_scope,
       (SELECT count(*) - count(DISTINCT candle_close_at) FROM journal) AS duplicates,
       (SELECT count(*) FROM candles WHERE NOT EXISTS (
           SELECT 1 FROM journal j WHERE j.candle_close_at = closed
       )) AS missing_candles,
       (SELECT count(*) FROM journal WHERE created_at >= l.deadline) AS late_decisions,
       (SELECT count(order_position_id) FROM journal) AS orders,
       (SELECT count(ai_usage_id) FROM journal) AS ai,
       (SELECT count(*) FROM paper_positions p WHERE p.account_id = l.account_id) AS positions,
       round(pg_database_size(current_database()) / 1048576.0, 2) AS db_mib
FROM launch l JOIN automation_states s USING (user_id, account_id)
JOIN paper_accounts a ON a.id = l.account_id;
