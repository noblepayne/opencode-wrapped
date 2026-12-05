-- Every session, reduced to the columns the report needs.
-- Read-only. One row per session; aggregation happens in the caller.
SELECT
    id,
    directory,
    model,
    cost,
    tokens_input,
    tokens_output,
    tokens_reasoning,
    tokens_cache_read,
    tokens_cache_write,
    time_created
FROM session_v2
