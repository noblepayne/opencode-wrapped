#!/usr/bin/env python3
"""Portability test: does this work on stores that are not the author's?

Run: python3 tests/test_portability.py

Cases that matter for a stranger: year boundaries in local time, missing
timestamps, an empty store, a foreign provider mix, and no `message` table.
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAIL = []


def db_at(path, rows, with_message=False):
    con = sqlite3.connect(path)
    con.execute("""create table session_v2(id text, directory text, model text, cost real,
        tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
        tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
    for r in rows:
        con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
    if with_message:
        con.execute("create table message(id text, session_id text, data text)")
    con.commit()
    con.close()


def row(sid, when, model, provider, ti=1000):
    ts = int(datetime.fromisoformat(when).timestamp() * 1000) if when else None
    return (sid, f"/home/stranger/{sid}", json.dumps({"id": model, "providerID": provider}),
            0.0, ti, 100, 0, 500, 0, ts, ts, "build", f"title {sid}")


def run(db, *args):
    env = dict(os.environ, OPENCODE_DB=str(db), OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
    res = subprocess.run([sys.executable, str(ROOT / "wrapped.py"), "stats", *args],
                         env=env, capture_output=True, text=True, timeout=120)
    return res


def check(label, cond, detail=""):
    if not cond:
        FAIL.append(f"{label}: {detail}")


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        # 1. year boundary in LOCAL time
        b = td / "boundary.db"
        db_at(b, [row("a", "2025-12-31 23:59:00", "m1", "openai"),
                  row("b", "2026-01-01 00:00:00", "m2", "openai")])
        y25 = json.loads(run(b, "--year", "2025").stdout)
        y26 = json.loads(run(b, "--year", "2026").stdout)
        dflt = json.loads(run(b).stdout)
        check("boundary 2025", y25["totals"]["sessions"] == 1, str(y25["totals"]["sessions"]))
        check("boundary 2026", y26["totals"]["sessions"] == 1, str(y26["totals"]["sessions"]))
        check("default year is newest", dflt["scope"]["year"] == 2026, str(dflt["scope"]))
        check("boundary excludes other year", y25["totals"]["tokens"] == 1600, str(y25["totals"]["tokens"]))

        # 2. null timestamps must not crash
        n = td / "nulltime.db"
        db_at(n, [row("a", "2026-03-01 12:00", "m1", "openai"), row("z", None, "m2", "openai")])
        res = run(n, "--all")
        check("null timestamp survives --all", res.returncode == 0, res.stderr[:200])
        if res.returncode == 0:
            d = json.loads(res.stdout)
            check("null timestamp counted in --all", d["totals"]["sessions"] == 2, str(d["totals"]["sessions"]))
        res = run(n)
        check("null timestamp survives default", res.returncode == 0, res.stderr[:200])

        # 3. empty store
        e = td / "empty.db"
        db_at(e, [])
        res = run(e)
        check("empty store exits 0", res.returncode == 0, res.stderr[:200])
        if res.returncode == 0:
            d = json.loads(res.stdout)
            check("empty store has 0 sessions", d["totals"]["sessions"] == 0)
            check("empty store cache_share is 0", d["totals"]["cache_share"] == 0.0, str(d["totals"]["cache_share"]))
            check("empty store no NaN", "NaN" not in res.stdout)

        # 4. foreign providers, no message table
        f = td / "foreign.db"
        db_at(f, [row("a", "2026-02-01 09:00", "claude-sonnet-5-5", "anthropic"),
                  row("b", "2026-02-02 09:00", "gpt-6-luna", "openai"),
                  row("c", "2026-02-03 09:00", "local-llama", "ollama")])
        d = json.loads(run(f, "--cost").stdout)
        buckets = {s["key"]: s["tokens"] for s in d["by_source"]}
        check("foreign compactions zero", d["totals"]["compactions"] == 0, str(d["totals"]))
        # anthropic/openai with no recorded cost: nothing was charged, so free,
        # not "other". A provider this tool has never heard of still classifies.
        check("unpriced foreign providers are free", buckets["free"] == 3200, str(buckets))
        check("ollama is local inference", buckets["local"] == 1600, str(buckets))

        # 5. absurd years
        for y in ("0", "-5", "99999"):
            res = run(b, "--year", y)
            check(f"bad year {y} exits 0", res.returncode == 0, res.stderr[:120])
            if res.returncode == 0:
                check(f"bad year {y} empty", json.loads(res.stdout)["totals"]["sessions"] == 0)

        # 6. A v1 store or a non-OpenCode database fails clearly, not with a
        #    sqlite message that means nothing to the person who ran it.
        v1 = td / "v1.db"
        con = sqlite3.connect(v1)
        con.execute("create table session(id text, directory text)")
        con.commit()
        con.close()
        res = run(v1)
        check("v1 store refused", res.returncode == 2, str(res.returncode))
        check("v1 store explained", "v1" in res.stderr.lower() or "v2" in res.stderr.lower(), res.stderr[:160])
        junk = td / "junk.db"
        con = sqlite3.connect(junk)
        con.execute("create table foo(x int)")
        con.commit()
        con.close()
        res = run(junk)
        check("non-opencode db refused", res.returncode == 2, str(res.returncode))
        check("non-opencode db explained", "session tables" in res.stderr, res.stderr[:160])


        # 7. The exact merge rule, with counts that differ per era:
        #      bash = max(part, session_message) + session_part
        #      compactions = max(v1 messages, v2 summaries)
        #    Equal counts per source would let max, prefer-one, and sum all pass.
        hy = td / "hybrid.db"
        con = sqlite3.connect(hy)
        con.execute("""create table session_v2(id text, directory text, model text, cost real,
            tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
            tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
        con.execute("create table part(id text, session_id text, data text)")
        con.execute("create table message(id text, session_id text, data text)")
        con.execute("""create table session_message(id text, session_id text, type text, seq int,
            time_created int, time_updated int, data text)""")
        con.execute("""create table session_part(message_id text, session_id text, ordinal int,
            type text, call_id text, time_created int, time_updated int, data text)""")
        ts = int(datetime.fromisoformat("2026-05-01 12:00").timestamp() * 1000)
        for sid in ("s1", "s2"):
            con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sid, f"/home/stranger/{sid}", json.dumps({"id": "m1", "providerID": "openai"}),
                         0.0, 1000, 100, 0, 500, 0, ts, ts, "build", "t"))

        def tools(con, table, sid, name, count, key):
            for i in range(count):
                con.execute(f"insert into {table} values (?,?,?)",
                            (f"{sid}-{table}-{name}-{i}", sid, json.dumps({"type": "tool", key: name})))

        # s1: part 2, message 3, session_part 4 -> 7; s2: part 5, message 1, part 2 -> 7.
        tools(con, "part", "s1", "bash", 2, "tool")
        tools(con, "part", "s2", "bash", 5, "tool")
        for i in range(3):
            con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                        (f"s1-msg-bash-{i}", "s1", "assistant", i, ts, ts,
                         json.dumps({"content": [{"type": "tool", "name": "bash"}]})))
        con.execute("insert into session_message values ('s1-msg-read','s1','assistant',9,?,?,?)",
                    (ts, ts, json.dumps({"content": [{"type": "tool", "name": "read"}]})))
        con.execute("insert into session_message values ('s2-msg-bash','s2','assistant',0,?,?,?)",
                    (ts, ts, json.dumps({"content": [{"type": "tool", "name": "bash"}]})))
        for i in range(4):
            con.execute("insert into session_part values (?,?,?,?,?,?,?,?)",
                        (f"s1-part-{i}", "s1", i, "tool", f"c1{i}", ts, ts,
                         json.dumps({"type": "tool", "name": "bash"})))
        con.execute("insert into session_part values ('s1-part-shell','s1',9,'tool','c19',?,?,?)",
                    (ts, ts, json.dumps({"type": "tool", "name": "shell"})))
        for i in range(2):
            con.execute("insert into session_part values (?,?,?,?,?,?,?,?)",
                        (f"s2-part-{i}", "s2", i, "tool", f"c2{i}", ts, ts,
                         json.dumps({"type": "tool", "name": "bash"})))

        # s1: 2 v1, 3 v2 -> 3; s2: 4 v1, 1 v2 -> 4.
        for i in range(2):
            con.execute("insert into message values (?,?,?)",
                        (f"s1-c1-{i}", "s1", json.dumps({"mode": "compaction"})))
        for i in range(4):
            con.execute("insert into message values (?,?,?)",
                        (f"s2-c1-{i}", "s2", json.dumps({"mode": "compaction"})))
        for i in range(3):
            con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                        (f"s1-c2-{i}", "s1", "assistant", 20 + i, ts, ts,
                         json.dumps({"summary": "compacted", "content": []})))
        con.execute("insert into session_message values ('s2-c2','s2','assistant',20,?,?,?)",
                    (ts, ts, json.dumps({"summary": "compacted", "content": []})))
        con.commit()
        con.close()
        d = json.loads(run(hy).stdout)
        by_name = {t["name"]: t["calls"] for t in d.get("tools") or []}
        check("merge rule: bash 7 + 7", by_name.get("bash") == 14, str(by_name))
        check("merge rule: message-only tool", by_name.get("read") == 1, str(by_name))
        check("merge rule: session_part adds", by_name.get("shell") == 1, str(by_name))
        check("merge rule: total", d["totals"]["tool_calls"] == 16, str(d["totals"]))
        check("compactions are magnitudes", d["totals"]["compactions"] == 7, str(d["totals"]))
        check("sessions_compacted counts sessions", d["totals"]["sessions_compacted"] == 2,
              str(d["totals"]))

        # 8. A v2 store with the message table but none of the v1 tables.
        vo = td / "v2only.db"
        con = sqlite3.connect(vo)
        con.execute("""create table session_v2(id text, directory text, model text, cost real,
            tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
            tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
        con.execute("""create table session_message(id text, session_id text, type text, seq int,
            time_created int, time_updated int, data text)""")
        con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("s1", "/home/stranger/s1", json.dumps({"id": "m1", "providerID": "openai"}),
                     0.0, 1000, 100, 0, 500, 0, ts, ts, "build", "t"))
        con.execute("insert into session_message values ('m1','s1','assistant',0,?,?,?)",
                    (ts, ts, json.dumps({"content": [{"type": "tool", "name": "read"}]})))
        con.commit()
        con.close()
        d = json.loads(run(vo).stdout)
        check("v2-only store counts tools", d["totals"]["tool_calls"] == 1, str(d["totals"]))
        check("v2-only store has no compactions", d["totals"]["compactions"] == 0, str(d["totals"]))

    print("\n".join(f"FAIL {f}" for f in FAIL) if FAIL else "portability audit OK")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
