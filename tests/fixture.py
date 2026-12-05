"""Fixture store shared by the tests.

A small v2-shaped database with known, deterministic values, so tests assert
numbers rather than whatever is in someone's real store. Deliberately hostile:

- paths and titles that must never survive `--share`
- a private provider name (`alice-internal`) and a secret model id
- a malformed model row (`{"id": 42}`) that must not crash
- an unknown remote provider (must land in `other`, never `local`)
- a non-zero cache-write, so a cache_share denominator test can distinguish
  including cache writes from ignoring them
- no `message` table at all, so the compaction query must degrade to zero

Dates are fixed local calendar days so streak/range assertions are stable.
"""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

# (id, directory, model, cost, in, out, reasoning, cache_read, cache_write, title, local_datetime)
ROWS = [
    ("s1", "/home/somebody/secret-project", {"id": "deepseek-v4.1-flash-free", "providerID": "opencode"},
     0.0, 1000, 200, 0, 5000, 500, "SECRET TITLE ONE", "2026-04-01 12:00"),
    ("s2", "/home/somebody/another/secret", {"id": "workhorse", "providerID": "opencode-go"},
     1.5, 2000, 400, 100, 8000, 0, "SECRET TITLE TWO", "2026-04-02 12:00"),
    ("s3", "/tmp/should-not-appear", {"id": "garbage", "providerID": "?"},
     0.0, 500, 50, 0, 0, 0, "SECRET TITLE THREE", "2026-04-03 12:00"),
    ("s4", "/home/somebody/internal", {"id": "secret-model", "providerID": "alice-internal"},
     0.0, 700, 100, 0, 0, 0, "SECRET TITLE FOUR", "2026-04-05 12:00"),
    ("s5", "/home/somebody/malformed", {"id": 42, "providerID": "opencode"},
     0.0, 300, 0, 0, 0, 0, "SECRET TITLE FIVE", "2026-04-05 18:00"),
    # Outside the default year on purpose: the scope filter must exclude it, and
    # --all / --year must be able to reach it.
    ("s6", "/home/somebody/old", {"id": "workhorse", "providerID": "opencode-go"},
     0.0, 900, 100, 0, 1000, 0, "SECRET TITLE SIX", "2025-06-01 12:00"),
]


def _epoch(local: str) -> int:
    return int(datetime.fromisoformat(local).timestamp() * 1000)


def build(dirpath: Path) -> Path:
    db = dirpath / "fixture.db"
    con = sqlite3.connect(db)
    con.execute(
        """create table session_v2(id text, directory text, model text, cost real,
           tokens_input int, tokens_output int, tokens_reasoning int,
           tokens_cache_read int, tokens_cache_write int, time_created int,
           time_updated int, agent text, title text)"""
    )
    con.execute("create table part(id text, session_id text, data text)")
    # Tool calls: two bash in s1, one edit in s2, one bash in the 2025 session.
    for i, (sid, tool) in enumerate([("s1", "bash"), ("s1", "bash"), ("s2", "edit"), ("s6", "bash")]):
        con.execute(
            "insert into part values (?,?,?)",
            (f"p{i}", sid, json.dumps({"type": "tool", "tool": tool})),
        )

    for sid, directory, model, cost, ti, to, tr, tcr, tcw, title, when in ROWS:
        ts = _epoch(when)
        con.execute(
            "insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, directory, json.dumps(model), cost, ti, to, tr, tcr, tcw, ts, ts + 5, "build", title),
        )
    con.commit()
    con.close()
    return db


# Golden contract for the fixture above. Every number is derivable by hand.
EXPECTED = {
    "sessions": 5,
    "input": 4500,
    "output": 750,
    "reasoning": 100,
    "cache_read": 13000,
    "cache_write": 500,
    "tokens": 4500 + 750 + 100 + 13000 + 500,   # 18850
    "models": 4,   # the malformed row has no usable id, so it is not a distinct model
    "compactions": 0,
    "tool_calls": 3,   # 2026 only: the 2025 session is out of scope
    "active_days": 4,
    "streak_days": 3,
    "range_days": 5,
    "busiest_day": "2026-04-05",
    "busiest_sessions": 2,
    "peak_hour": 12,
}
EXPECTED_CACHE_SHARE = round(13000 / 18850, 3)          # 0.690

# The same fixture seen through other scopes.
ALL_TIME = {"sessions": 6, "tokens": 18850 + 2000, "input": 4500 + 900,
            "output": 750 + 100, "cache_read": 13000 + 1000, "reasoning": 100,
            "cache_write": 500}
YEAR_2025 = {"sessions": 1, "tokens": 2000}
EXPECTED_TOOLS = [("bash", 2), ("edit", 1)]
ALL_TIME_TOOLS = [("bash", 3), ("edit", 1)]
# cost-first classification: s1/s6 cost 0 -> free; s2 cost 1.5 + Go -> allowance;
# s3 unknown provider, cost 0 -> free; s4 parsed but zero cost -> free; s5 malformed -> unknown
EXPECTED_BUCKETS = {"free": 8050, "allowance": 10500, "paid": 0, "local": 0, "unknown": 300}
# In share mode: whitelisted providers survive in token order, everything else is private-N.
# project labels are basenames by default, project-N under --share
# Ranked by tokens, as build() returns them.
EXPECTED_PROJECTS = ["secret", "secret-project", "internal", "should-not-appear", "malformed"]

EXPECTED_SHARE_MODELS = ["workhorse", "deepseek-v4.1-flash-free",
                         "private-model-1", "private-model-2", "private-model-3"]
