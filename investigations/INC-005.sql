-- INC-005. Run in MySQL 8 against the fixed seed described in INC-005.md.
START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY;
SET @day = CAST('2026-12-24' AS DATE);
SET @utc_start = CAST(@day AS DATETIME);
SET @utc_end = @utc_start + INTERVAL 1 DAY;
SET @ist_start = @utc_start - INTERVAL 330 MINUTE;
SET @ist_end = @utc_end - INTERVAL 330 MINUTE;

-- 1. Compare the application report with two cuts of the same gateway ledger.
WITH entries AS (
    SELECT 'Hotel IST' AS report, 'CHARGE' AS kind, amount
    FROM payments
    WHERE status = 'SUCCESS' AND paid_at >= @ist_start AND paid_at < @ist_end
    UNION ALL
    SELECT 'Hotel IST', 'REFUND', amount
    FROM refunds
    WHERE status = 'SUCCESS' AND processed_at >= @ist_start AND processed_at < @ist_end
    UNION ALL
    SELECT 'Gateway UTC', type, amount
    FROM gateway_transactions
    WHERE status = 'SUCCESS' AND created_at >= @utc_start AND created_at < @utc_end
    UNION ALL
    SELECT 'Gateway IST', type, amount
    FROM gateway_transactions
    WHERE status = 'SUCCESS' AND created_at >= @ist_start AND created_at < @ist_end
)
SELECT report, SUM(kind = 'CHARGE') AS charges, SUM(kind = 'REFUND') AS refunds,
       SUM(IF(kind = 'CHARGE', amount, 0)) AS gross_inr,
       SUM(IF(kind = 'REFUND', amount, 0)) AS refunded_inr,
       SUM(IF(kind = 'CHARGE', amount, -amount)) AS net_inr
FROM entries
GROUP BY report
ORDER BY report;

-- 2. Isolate the two non-overlapping intervals. Delta is hotel minus gateway UTC.
WITH boundary AS (
    SELECT type,
           IF(created_at < @utc_start, 'IST only', 'UTC only') AS bucket,
           IF(type = 'CHARGE', amount, -amount) AS net
    FROM gateway_transactions
    WHERE status = 'SUCCESS'
      AND ((created_at >= @ist_start AND created_at < @utc_start)
        OR (created_at >= @ist_end AND created_at < @utc_end))
)
SELECT bucket, COUNT(*) AS transactions, SUM(type = 'CHARGE') AS charges,
       SUM(type = 'REFUND') AS refunds, SUM(net) AS net_inr,
       SUM(IF(bucket = 'IST only', net, -net)) AS delta_inr
FROM boundary
GROUP BY bucket WITH ROLLUP;

-- 3. Reconcile every successful reference across both windows in both directions.
WITH sides AS (
    SELECT gateway_txn_id AS ref, 'CHARGE' AS kind, amount, paid_at AS event_time, 'hotel' AS src
    FROM payments
    WHERE status = 'SUCCESS' AND paid_at >= @ist_start AND paid_at < @utc_end
    UNION ALL
    SELECT gateway_refund_id, 'REFUND', amount, processed_at, 'hotel'
    FROM refunds
    WHERE status = 'SUCCESS' AND processed_at >= @ist_start AND processed_at < @utc_end
    UNION ALL
    SELECT gateway_ref, type, amount, created_at, 'gateway'
    FROM gateway_transactions
    WHERE status = 'SUCCESS' AND created_at >= @ist_start AND created_at < @utc_end
), pairs AS (
    SELECT ref, kind, SUM(src = 'hotel') AS hotel_rows, SUM(src = 'gateway') AS gateway_rows,
           MIN(amount) AS low_amount, MAX(amount) AS high_amount,
           MIN(event_time) AS first_seen, MAX(event_time) AS last_seen
    FROM sides
    GROUP BY ref, kind
)
SELECT COUNT(*) AS reference_groups,
       SUM(hotel_rows <> 1 OR gateway_rows <> 1 OR ref IS NULL) AS missing_or_repeated,
       SUM(low_amount <> high_amount) AS amount_mismatches,
       SUM(first_seen <> last_seen) AS timestamp_mismatches
FROM pairs;

-- 4. Inspect one transaction from each side of the date boundary.
WITH samples AS (
    SELECT gateway_ref, type, amount, created_at,
           ROW_NUMBER() OVER (PARTITION BY DATE(created_at) ORDER BY created_at, id) AS seq
    FROM gateway_transactions
    WHERE status = 'SUCCESS'
      AND ((created_at >= @ist_start AND created_at < @utc_start)
        OR (created_at >= @ist_end AND created_at < @utc_end))
)
SELECT gateway_ref, type, amount, created_at AS event_utc,
       created_at + INTERVAL 330 MINUTE AS event_ist
FROM samples
WHERE seq = 1
ORDER BY created_at;
COMMIT;
