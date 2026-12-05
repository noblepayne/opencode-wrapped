-- Tool calls per session. The caller sums only the sessions inside the selected
-- scope, so a year view reports that year's tools. Stores without a `part`
-- table (older or trimmed) report an empty list.
SELECT
    session_id,
    json_extract(data, '$.tool') AS tool,
    COUNT(*) AS calls
FROM part
WHERE json_extract(data, '$.type') = 'tool'
  AND json_extract(data, '$.tool') IS NOT NULL
GROUP BY session_id, tool
