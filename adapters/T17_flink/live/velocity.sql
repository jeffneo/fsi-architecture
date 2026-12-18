-- T17 live check: payment velocity per account in 10-minute event-time tumbling windows (Flink SQL, batch execution).
SET 'execution.runtime-mode' = 'batch';
SET 'table.dml-sync' = 'true';
SET 'table.local-time-zone' = 'UTC';
SET 'sql-client.execution.result-mode' = 'tableau';

CREATE TABLE payment_events (
  account STRING,
  ts TIMESTAMP(3),
  WATERMARK FOR ts AS ts - INTERVAL '5' SECOND
) WITH ('connector' = 'filesystem', 'path' = 'file:///live/events.csv', 'format' = 'csv');

CREATE TABLE velocity_summaries (
  account STRING,
  windowEnd STRING,
  `count` BIGINT,
  revision INT,
  expiresAt STRING
) WITH ('connector' = 'filesystem', 'path' = 'file:///live/out/summaries', 'format' = 'json');

INSERT INTO velocity_summaries
SELECT account,
       DATE_FORMAT(window_end, 'yyyy-MM-dd''T''HH:mm:ss''Z'''),
       COUNT(*),
       1,
       DATE_FORMAT(window_end + INTERVAL '1' HOUR, 'yyyy-MM-dd''T''HH:mm:ss''Z''')
FROM TABLE(TUMBLE(TABLE payment_events, DESCRIPTOR(ts), INTERVAL '10' MINUTES))
GROUP BY account, window_start, window_end;
