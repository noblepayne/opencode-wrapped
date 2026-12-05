#!/usr/bin/env python3
"""Legacy v1 file-store test: a second history must merge, not duplicate.

The store under test is the JSON layout OpenCode 1.1.x wrote:
storage/session|message|part. The v2 fixture provides the overlapping session,
so the test proves v2 wins a shared id instead of adding its tokens twice.

    python3 tests/test_legacy.py
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FAIL = []


def check(label, cond, detail=""):
    if not cond:
        FAIL.append(label + (f": {detail}" if detail else ""))


def _epoch(local: str) -> int:
    return int(datetime.fromisoformat(local).timestamp() * 1000)


def write_store(base: Path) -> Path:
    """One legacy session, one shared id, one tool, one compaction."""
    (base / "session" / "proj").mkdir(parents=True)
    (base / "message" / "s-shared").mkdir(parents=True)
    (base / "message" / "s1").mkdir(parents=True)
    (base / "part" / "msg_shared").mkdir(parents=True)

    created = _epoch("2026-06-01 10:00")
    (base / "session" / "proj" / "s-legacy.json").write_text(json.dumps({
        "id": "s-shared", "directory": "/home/somebody/legacy-project",
        "title": "old work", "time": {"created": created},
    }))
    # V2 owns s1, so this copy must be ignored entirely.
    (base / "session" / "proj" / "s1.json").write_text(json.dumps({
        "id": "s1", "directory": "/home/somebody/secret-project",
        "title": "duplicate", "time": {"created": created},
    }))
    (base / "message" / "s-shared" / "msg_shared.json").write_text(json.dumps({
        "id": "msg_shared", "sessionID": "s-shared", "role": "assistant",
        "time": {"created": created}, "modelID": "old-model", "providerID": "openai",
        "cost": 0.0,
        "tokens": {"input": 1000, "output": 100, "reasoning": 0,
                   "cache": {"read": 500, "write": 0}},
    }))
    (base / "message" / "s1" / "msg_dup.json").write_text(json.dumps({
        "id": "msg_dup", "sessionID": "s1", "role": "assistant",
        "time": {"created": created}, "modelID": "old-model", "providerID": "openai",
        "cost": 9.0,
        "tokens": {"input": 10_000_000, "output": 1, "reasoning": 0,
                   "cache": {"read": 0, "write": 0}},
    }))
    (base / "part" / "msg_shared" / "p1.json").write_text(json.dumps({
        "id": "p1", "sessionID": "s-shared", "messageID": "msg_shared",
        "type": "tool", "tool": "bash", "callID": "call_1",
    }))
    (base / "part" / "msg_shared" / "p2.json").write_text(json.dumps({
        "id": "p2", "sessionID": "s-shared", "messageID": "msg_shared",
        "type": "compaction",
    }))
    return base




def write_sqlite_store(path: Path, duplicate: bool = True) -> Path:
    """A v1 SQLite store: session counters, one tool part, one compaction part."""
    con = sqlite3.connect(path)
    con.execute("""create table session(id text, directory text, model text, cost real,
        tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
        tokens_cache_write int, time_created int)""")
    con.execute("create table part(id text, session_id text, data text)")
    created = _epoch("2026-06-01 10:00")
    rows = [("s-shared", "/home/somebody/legacy-db", json.dumps({"id": "old-model", "providerID": "openai"}),
             0.0, 1000, 100, 0, 500, 0, created)]
    if duplicate:
        # V2 owns s1; 10M tokens here would be a visible double count.
        rows.append(("s1", "/home/somebody/secret-project",
                     json.dumps({"id": "old-model", "providerID": "openai"}),
                     9.0, 10_000_000, 1, 0, 0, 0, created))
    for r in rows:
        con.execute("insert into session values (?,?,?,?,?,?,?,?,?,?)", r)
    con.execute("insert into part values ('p1','s-shared',?)",
                (json.dumps({"type": "tool", "tool": "grep"}),))
    con.execute("insert into part values ('p2','s-shared',?)",
                (json.dumps({"type": "compaction"}),))
    con.commit()
    con.close()
    return path







def write_message_compaction_store(base: Path) -> Path:
    """One session whose only compaction marker is a message mode field."""
    (base / "session" / "p").mkdir(parents=True)
    (base / "message" / "s-mc").mkdir(parents=True)
    created = _epoch("2026-06-05 10:00")
    (base / "session" / "p" / "s-mc.json").write_text(json.dumps({
        "id": "s-mc", "directory": "/home/somebody/msg-compaction",
        "time": {"created": created},
    }))
    (base / "message" / "s-mc" / "m.json").write_text(json.dumps({
        "id": "m", "sessionID": "s-mc", "role": "assistant", "mode": "compaction",
        "time": {"created": created}, "modelID": "m", "providerID": "p", "cost": 0.0,
        "tokens": {"input": 1000, "output": 100, "reasoning": 0,
                   "cache": {"read": 500, "write": 0}},
    }))
    return base

def write_message_only_store(path: Path) -> Path:
    """An older v1 SQLite store: no session counters, two assistant messages."""
    con = sqlite3.connect(path)
    con.execute("create table session(id text, directory text, time_created int)")
    con.execute("create table message(id text, session_id text, data text)")
    created = _epoch("2026-06-01 10:00")
    con.execute("insert into session values ('s-msg', '/home/somebody/msg-only', ?)", (created,))
    for i, (input_tokens, output_tokens, cache, model) in enumerate([
        (1000, 100, 500, "old-model"),
        (500, 50, 0, "new-model"),
    ]):
        con.execute("insert into message values (?,?,?)", (f"m{i}", "s-msg", json.dumps({
            "id": f"m{i}", "sessionID": "s-msg", "role": "assistant",
            "time": {"created": created + i * 1000}, "modelID": model, "providerID": "openai",
            "cost": 0.0,
            "tokens": {"input": input_tokens, "output": output_tokens, "reasoning": 0,
                       "cache": {"read": cache, "write": 0}},
        })))
    con.commit()
    con.close()
    return path

def write_scope_store(base: Path) -> Path:
    """Three sessions: one in 2026, one in 2025, one with no timestamp."""
    (base / "session" / "p").mkdir(parents=True)
    rows = [("s-shared", "2026-06-01 10:00"), ("s-2025", "2025-06-01 10:00"), ("s-null", None)]
    for sid, when in rows:
        session = {"id": sid, "directory": "/home/somebody/scope"}
        if when:
            session["time"] = {"created": _epoch(when)}
        (base / "session" / "p" / f"{sid}.json").write_text(json.dumps(session))
        (base / "message" / sid).mkdir(parents=True)
        message = {
            "id": f"m-{sid}", "sessionID": sid, "role": "assistant",
            "modelID": "m", "providerID": "openai", "cost": 0.0,
            "tokens": {"input": 1000, "output": 100, "reasoning": 0,
                       "cache": {"read": 500, "write": 0}},
        }
        if when:
            message["time"] = {"created": _epoch(when)}
        (base / "message" / sid / "m.json").write_text(json.dumps(message))
    return base

def run(db: Path, store: Path | None, *args):
    env = dict(os.environ, OPENCODE_DB=str(db),
               OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
    cmd = [sys.executable, str(ROOT / "wrapped.py"), "stats"]
    for path in ([store] if isinstance(store, (str, Path)) else (store or [])):
        cmd += ["--legacy-store", str(path)]
    cmd += list(args)
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        db = fixture.build(td)
        store = write_store(td / "store")

        plain = json.loads(run(db, None).stdout)
        merged = json.loads(run(db, store).stdout)

        check("legacy adds a session", merged["totals"]["sessions"] == plain["totals"]["sessions"] + 1,
              f'{plain["totals"]["sessions"]} -> {merged["totals"]["sessions"]}')
        check("legacy adds tokens", merged["totals"]["tokens"] == plain["totals"]["tokens"] + 1600,
              f'{plain["totals"]["tokens"]} -> {merged["totals"]["tokens"]}')
        check("legacy adds a tool call", merged["totals"]["tool_calls"] == plain["totals"]["tool_calls"] + 1,
              f'{plain["totals"]["tool_calls"]} -> {merged["totals"]["tool_calls"]}')
        check("legacy adds a compaction", merged["totals"]["compactions"] == 1,
              str(merged["totals"]["compactions"]))
        # The duplicate copy carries 10M input tokens on purpose; if v2 did not
        # win the shared id, that number would land here.
        check("shared id is not doubled", merged["totals"]["input"] == plain["totals"]["input"] + 1000,
              str(merged["totals"]["input"]))
        legacy_tools = {t["name"]: t["calls"] for t in merged["tools"]}
        check("legacy tool name is read", legacy_tools.get("bash") == plain_tools(plain).get("bash", 0) + 1,
              str(legacy_tools))

        # Scope applies to legacy rows like any other: a 2025 session stays out
        # of the default year, a null timestamp appears only under --all, and
        # neither fabricates a 1970 date.
        scope_store = write_scope_store(td / "scope-store")
        dflt = json.loads(run(db, scope_store).stdout)
        check("legacy year scope: default", dflt["totals"]["sessions"] == plain["totals"]["sessions"] + 1,
              str(dflt["totals"]["sessions"]))
        y25 = json.loads(run(db, scope_store, "--year", "2025").stdout)
        check("legacy year scope: 2025", y25["totals"]["tokens"] == 3600, str(y25["totals"]["tokens"]))
        all_time = json.loads(run(db, scope_store, "--all").stdout)
        check("legacy year scope: all", all_time["totals"]["sessions"] == 9,
              str(all_time["totals"]["sessions"]))
        check("null timestamp does not invent 1970", "1970" not in json.dumps(all_time),
              "1970 leaked")
        check("null timestamp does not move the range",
              (all_time.get("range") or {}).get("start") == "2025-06-01", str(all_time.get("range")))

        # A file store may mark a compaction only on the message, not in a part.
        mc_store = write_message_compaction_store(td / "msg-compaction")
        mc_doc = json.loads(run(db, mc_store).stdout)
        check("file store reads message compactions", mc_doc["totals"]["compactions"] == 1,
              str(mc_doc["totals"]["compactions"]))

        # A tarball with root-level session/ entries, no storage/ prefix.
        root_tar = td / "root.tar.gz"
        with tarfile.open(root_tar, "w:gz") as archive:
            for name in ("session", "message", "part"):
                archive.add(store / name, arcname=name)
        root_doc = json.loads(run(db, root_tar).stdout)
        check("root-level tarball loads", root_doc["totals"] == merged["totals"],
              f'{merged["totals"]} vs {root_doc["totals"]}')

        # A missing store with a space in its parent must not leak that parent.
        spaced = td / "alice smith" / "store"
        res = run(db, spaced)
        check("missing store explained", res.returncode == 2, str(res.returncode))
        check("missing store path is redacted", "alice smith" not in res.stderr, res.stderr[:200])

        # Counter-less SQLite v1: sum every assistant message, take the latest
        # model, and refuse a message that is missing its counters.
        msg_store = write_message_only_store(td / "msg-only.db")
        msg_doc = json.loads(run(db, msg_store).stdout)
        check("message-only store sums counters",
              msg_doc["totals"]["tokens"] == plain["totals"]["tokens"] + 2150,
              str(msg_doc["totals"]["tokens"]))
        check("message-only store takes the latest model",
              any(m["model"] == "new-model" for m in msg_doc["top_models"]),
              str(msg_doc["top_models"]))

        bad_sql = td / "bad-counters.db"
        con = sqlite3.connect(bad_sql)
        con.execute("create table session(id text, directory text, time_created int)")
        con.execute("create table message(id text, session_id text, data text)")
        con.execute("insert into session values ('s-bad', '/home/somebody/bad', ?)",
                    (_epoch("2026-06-02 10:00"),))
        con.execute("insert into message values ('m', 's-bad', ?)",
                    (json.dumps({"role": "assistant", "modelID": "m", "providerID": "p"}),))
        con.commit()
        con.close()
        res = run(db, bad_sql)
        check("sqlite missing counters refused", res.returncode == 2, str(res.returncode))
        check("sqlite refusal names the session", "s-bad" in res.stderr, res.stderr[:200])

        # The archive is a tarball, so the same store must load from one.
        packed = td / "store.tar.gz"
        with tarfile.open(packed, "w:gz") as archive:
            archive.add(store, arcname="storage")
        from_tar = json.loads(run(db, packed).stdout)
        def strip(doc):
            return {k: v for k, v in doc.items() if k != "generated_at"}

        check("tarball reads the same document", strip(from_tar) == strip(merged),
              "documents differ")


        # A v1 SQLite store, including one session id that v2 already owns.
        sqlite_store = write_sqlite_store(td / "legacy.db")
        from_db = json.loads(run(db, sqlite_store).stdout)
        check("sqlite legacy adds one session", from_db["totals"]["sessions"] == plain["totals"]["sessions"] + 1,
              f'{plain["totals"]["sessions"]} -> {from_db["totals"]["sessions"]}')
        check("sqlite legacy adds tokens", from_db["totals"]["tokens"] == plain["totals"]["tokens"] + 1600,
              str(from_db["totals"]["tokens"]))
        check("sqlite duplicate ignored", from_db["totals"]["input"] == plain["totals"]["input"] + 1000,
              str(from_db["totals"]["input"]))
        check("sqlite legacy adds a tool", from_db["totals"]["tool_calls"] == plain["totals"]["tool_calls"] + 1,
              str(from_db["totals"]["tool_calls"]))
        check("sqlite legacy adds a compaction", from_db["totals"]["compactions"] == 1,
              str(from_db["totals"]["compactions"]))

        # The real shape: a database that already has session_v2 and a v1 table.
        # Only the v1-only session may join, even when the file is its own path.
        hybrid = td / "hybrid.db"
        con = sqlite3.connect(hybrid)
        con.execute("""create table session_v2(id text, directory text, model text, cost real,
            tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
            tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
        con.execute("""create table session(id text, directory text, model text, cost real,
            tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
            tokens_cache_write int, time_created int)""")
        con.execute("create table part(id text, session_id text, data text)")
        con.execute("create table message(id text, session_id text, data text)")
        ts = _epoch("2026-06-01 10:00")
        con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("s1", "/home/somebody/secret-project",
                     json.dumps({"id": "m1", "providerID": "openai"}), 0.0, 1000, 100, 0, 500, 0,
                     ts, ts, "build", "t"))
        for sid, tokens in (("s1", 10_000_000), ("s-shared", 1000)):
            con.execute("insert into session values (?,?,?,?,?,?,?,?,?,?)",
                        (sid, "/home/somebody/p", json.dumps({"id": "m1", "providerID": "openai"}),
                         0.0, tokens, 100, 0, 500, 0, ts))
        con.execute("insert into part values ('p1','s-shared',?)",
                    (json.dumps({"type": "tool", "tool": "grep"}),))
        con.execute("insert into part values ('p2','s-shared',?)",
                    (json.dumps({"type": "compaction"}),))
        # The same compaction is also a message, which the main query already
        # reads. The legacy path must add only the part-recorded events it
        # cannot see, so this stays one.
        con.execute("insert into message values ('c1','s-shared',?)",
                    (json.dumps({"mode": "compaction"}),))
        con.commit()
        con.close()
        res = run(hybrid, hybrid)
        check("hybrid store reads", res.returncode == 0, res.stderr[:200])
        if res.returncode == 0:
            d = json.loads(res.stdout)
            check("hybrid adds only the orphan", d["totals"]["sessions"] == 2, str(d["totals"]["sessions"]))
            check("hybrid does not double the shared id", d["totals"]["input"] == 2000, str(d["totals"]["input"]))
            check("hybrid reads the orphan tool", d["totals"]["tool_calls"] == 1, str(d["totals"]["tool_calls"]))
            check("hybrid compaction not doubled", d["totals"]["compactions"] == 1, str(d["totals"]["compactions"]))

            # A copy of the hybrid file is not the same path. The counts must
            # still match, because the merge is by session, not by path.
            copy = td / "hybrid-copy.db"
            shutil.copy(hybrid, copy)
            d_copy = json.loads(run(hybrid, copy).stdout)
            check("copied hybrid does not double count",
                  d_copy["totals"]["tool_calls"] == d["totals"]["tool_calls"]
                  and d_copy["totals"]["compactions"] == d["totals"]["compactions"],
                  f'{d["totals"]} vs {d_copy["totals"]}')

        # Two legacy sources at once: both have a session called s-old and both
        # carry the duplicate s1, so this also proves legacy ids are deduped.
        both = json.loads(run(db, [store, sqlite_store]).stdout)
        # Both legacy sources carry s-shared. The first source wins, so one
        # session and one token set are added, not two.
        check("legacy ids dedupe across sources", both["totals"]["sessions"] == plain["totals"]["sessions"] + 1,
              str(both["totals"]["sessions"]))
        check("legacy tokens dedupe across sources", both["totals"]["tokens"] == plain["totals"]["tokens"] + 1600,
              str(both["totals"]["tokens"]))
        # s1 carries 10M input in each legacy store; if either copy were counted
        # this would be in the millions.
        check("two stores ignore the shared v2 id", both["totals"]["input"] == plain["totals"]["input"] + 1000,
              str(both["totals"]["input"]))

        # Missing counters must be refused, not filled with zeros.
        broken = td / "broken"
        (broken / "session" / "p").mkdir(parents=True)
        (broken / "message" / "s-bad").mkdir(parents=True)
        (broken / "session" / "p" / "s-bad.json").write_text(json.dumps({
            "id": "s-bad", "directory": "/home/somebody/bad",
            "time": {"created": _epoch("2026-06-02 10:00")},
        }))
        (broken / "message" / "s-bad" / "m.json").write_text(json.dumps({
            "id": "m", "sessionID": "s-bad", "role": "assistant",
            "time": {"created": _epoch("2026-06-02 10:00")}, "modelID": "m", "providerID": "p",
        }))
        res = run(db, broken)
        check("missing counters refused", res.returncode == 2, str(res.returncode))
        check("refusal names the session", "s-bad" in res.stderr, res.stderr[:200])

        # Partial counters are refused too, not filled with zeros.
        partial = td / "partial"
        (partial / "session" / "p").mkdir(parents=True)
        (partial / "message" / "s-part").mkdir(parents=True)
        (partial / "session" / "p" / "s-part.json").write_text(json.dumps({
            "id": "s-part", "directory": "/home/somebody/partial",
            "time": {"created": _epoch("2026-06-03 10:00")},
        }))
        (partial / "message" / "s-part" / "m.json").write_text(json.dumps({
            "id": "m", "sessionID": "s-part", "role": "assistant",
            "time": {"created": _epoch("2026-06-03 10:00")},
            "modelID": "m", "providerID": "p", "cost": 0.0,
            "tokens": {"input": 1000},
        }))
        res = run(db, partial)
        check("partial counters refused", res.returncode == 2, str(res.returncode))
        check("partial refusal names the missing count", "output" in res.stderr, res.stderr[:200])

        # A counter-less session table with no message table cannot be derived.
        no_messages = td / "no-messages.db"
        con = sqlite3.connect(no_messages)
        con.execute("create table session(id text, directory text, time_created int)")
        con.execute("insert into session values ('s-nm', '/home/somebody/nm', ?)",
                    (_epoch("2026-06-04 10:00"),))
        con.commit()
        con.close()
        res = run(db, no_messages)
        check("counter-less store without messages refused", res.returncode == 2, str(res.returncode))

    print("\n".join(f"FAIL {f}" for f in FAIL) if FAIL else "legacy store OK")
    return 1 if FAIL else 0


def plain_tools(doc: dict) -> dict:
    return {t["name"]: t["calls"] for t in doc.get("tools") or []}


if __name__ == "__main__":
    sys.exit(main())
