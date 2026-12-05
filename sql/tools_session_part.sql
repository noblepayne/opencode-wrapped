-- Tool calls from the `session_part` era (v2 stores that split parts into their
-- own table). Same row shape as the other tool sources so the caller can merge
-- them per session and tool. These rows do not overlap `session_message`.
SELECT
    session_id,
    json_extract(data, '$.name') AS tool,
    COUNT(*) AS calls
FROM session_part
WHERE json_extract(data, '$.type') = 'tool'
  AND json_extract(data, '$.name') IS NOT NULL
GROUP BY session_id, tool
