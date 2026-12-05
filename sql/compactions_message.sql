-- Compactions from the v2 message store. A compaction is a message carrying a
-- non-null `summary`; the v1 `message` table marked it with `mode=compaction`.
-- The caller takes the larger count per session, because both tables describe
-- the same migrated events.
SELECT
    session_id,
    COUNT(*) AS compactions
FROM session_message
WHERE json_extract(data, '$.summary') IS NOT NULL
GROUP BY session_id
