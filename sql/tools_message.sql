-- Tool calls from the v2 message store. A v2 message carries its parts inline,
-- and a tool part names the tool in `name` (the v1 `part` table used `tool`).
-- The caller merges this with the v1 table and the newer `session_part` era.
SELECT
    session_id,
    json_extract(part.value, '$.name') AS tool,
    COUNT(*) AS calls
FROM session_message message, json_each(message.data, '$.content') part
WHERE json_extract(part.value, '$.type') = 'tool'
  AND json_extract(part.value, '$.name') IS NOT NULL
GROUP BY session_id, tool
