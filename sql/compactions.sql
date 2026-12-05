-- Compaction counts per session. The caller sums only the sessions inside the
-- selected scope, so a year view does not report other years' compactions.
-- A store without the v2 message shape (v1, or a trimmed database) has no
-- `message` table at all; the caller checks before running this.
SELECT
    session_id,
    COUNT(*) AS compactions
FROM message
WHERE json_extract(data, '$.mode') = 'compaction'
GROUP BY session_id
