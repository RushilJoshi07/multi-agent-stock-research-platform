-- Print a fingerprint of the six imported tables. Run it on the old database and on Fathom's,
-- then diff the two outputs: they must be identical. Reads only.
--
--   Old side:  PGOPTIONS='-c default_transaction_read_only=on' \
--              psql -h localhost -p 5432 -d strategy_research -v conv= -f scripts/restore/compare.sql
--   Fathom:    psql -h localhost -p 5433 -U fathom -d fathom -v conv= -f scripts/restore/compare.sql
--
-- `conv` is pasted after every timestamp column. Leave it empty while both sides store naive
-- timestamps (after the restore). After migration 0002, run the old side with
--   -v conv="AT TIME ZONE 'America/New_York'"
-- and Fathom's with it empty: both then print the same instants, in UTC.
\set ON_ERROR_STOP on
\pset format unaligned
\pset tuples_only on
SET TIME ZONE 'UTC';
SET DateStyle = 'ISO, YMD';
BEGIN TRANSACTION READ ONLY;

SELECT 'count', 'price_bars', count(*) FROM price_bars;
SELECT 'count', 'corporate_actions_log', count(*) FROM corporate_actions_log;
SELECT 'count', 'universe_snapshots', count(*) FROM universe_snapshots;
SELECT 'count', 'ticker_metadata', count(*) FROM ticker_metadata;
SELECT 'count', 'ingestion_runs', count(*) FROM ingestion_runs;
SELECT 'count', 'ingestion_run_tickers', count(*) FROM ingestion_run_tickers;
SELECT 'price_bars tickers, first, last', count(DISTINCT ticker), min(date), max(date) FROM price_bars;

-- The five small tables, whole, in primary-key order. COLLATE "C" because the two servers may
-- sort text differently.
SELECT 'md5', 'corporate_actions_log', md5(string_agg(ROW(id, ticker, action_type, action_date,
    value, detected_at :conv)::text, E'\n' ORDER BY id)) FROM corporate_actions_log;
SELECT 'md5', 'universe_snapshots', md5(string_agg(ROW(snapshot_at :conv, ticker, security_name,
    gics_sector, gics_sub_industry)::text, E'\n' ORDER BY snapshot_at, ticker COLLATE "C"))
    FROM universe_snapshots;
SELECT 'md5', 'ticker_metadata', md5(string_agg(ROW(ticker, sector, industry, listing_status,
    updated_at :conv)::text, E'\n' ORDER BY ticker COLLATE "C")) FROM ticker_metadata;
SELECT 'md5', 'ingestion_runs', md5(string_agg(ROW(id, started_at :conv, finished_at :conv,
    status)::text, E'\n' ORDER BY id COLLATE "C")) FROM ingestion_runs;
SELECT 'md5', 'ingestion_run_tickers', md5(string_agg(ROW(id, run_id, ticker, status,
    rows_written, error)::text, E'\n' ORDER BY id)) FROM ingestion_run_tickers;

-- Must be t: the next generated id is past every restored one.
SELECT 'sequence past max(id)', 'corporate_actions_log',
    (SELECT last_value FROM corporate_actions_log_id_seq) >= (SELECT max(id) FROM corporate_actions_log);
SELECT 'sequence past max(id)', 'ingestion_run_tickers',
    (SELECT last_value FROM ingestion_run_tickers_id_seq) >= (SELECT max(id) FROM ingestion_run_tickers);

-- Prices per ticker, so a difference names the ticker.
SELECT 'prices', ticker, count(*), min(date), max(date), md5(string_agg(ROW(ticker, date,
    raw_open, raw_high, raw_low, raw_close, raw_volume,
    adj_open, adj_high, adj_low, adj_close, adj_volume, fetched_at :conv)::text,
    E'\n' ORDER BY date))
FROM price_bars GROUP BY ticker ORDER BY ticker COLLATE "C";

COMMIT;
