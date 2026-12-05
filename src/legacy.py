#!/usr/bin/env python3
"""Read a v1 file-based OpenCode store into the report's session shape.

OpenCode 1.1.x kept everything as JSON files:

    storage/session/<projectID>/<sessionID>.json
    storage/message/<sessionID>/<messageID>.json
    storage/part/<messageID>/<partID>.json

A directory or a tarball of one is read only. Nothing here writes, migrates, or
extracts to disk. Sessions carry no model, cost or token fields; those live on
the assistant messages and are summed here, which is what the v2 migration does.

This is deliberately strict: if an assistant message is missing its token
counters, the store is refused rather than filled with zeros. A zero would be a
lie the contract cannot express, and the renderers would report it as history.
"""
import json
import sqlite3
import tarfile
from collections import Counter
from pathlib import Path, PurePosixPath


class LegacyStoreError(RuntimeError):
    """The file store is not shaped like a v1 OpenCode store."""


def load(path: str | Path) -> list[dict]:
    """Return one normalized record per session, ready to append to the rows.

    Counts are merged with the table sources by taking the larger per session, so
    a store passed twice (a hybrid database as its own legacy path, or a copy of
    it) cannot double count.
    """
    location = Path(path).expanduser()
    if not location.exists():
        raise LegacyStoreError(f"legacy store not found: {location.name}")
    if location.is_file():
        with location.open("rb") as handle:
            magic = handle.read(16)
        if magic == b"SQLite format 3\x00":
            return _load_sqlite(location)
        return _load_tar(location)
    return _load_dir(location)


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

def _load_dir(root: Path) -> list[dict]:
    base = root / "storage" if (root / "storage").is_dir() else root
    if not (base / "session").is_dir():
        raise LegacyStoreError(f"no storage/session directory under {root.name}")
    sessions: dict[str, dict] = {}
    for path in (base / "session").glob("*/*.json"):
        data = _read_json(path.read_bytes())
        sessions[data.get("id") or path.stem] = data
    return _assemble(
        sessions,
        messages=_group((base / "message").glob("*/*.json")),
        parts=_group((base / "part").glob("*/*.json")),
    )


def _load_tar(path: Path) -> list[dict]:
    try:
        with tarfile.open(path, "r:gz") as archive:
            return _from_tar(path, archive)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise LegacyStoreError(f"cannot read {path.name}: {exc}") from exc


def _from_tar(path: Path, archive: tarfile.TarFile) -> list[dict]:
    members = archive.getmembers()
    # Only .json leaves; the archive also holds session diffs and todos,
    # which are not session history.
    sessions: dict[str, dict] = {}
    message_members: list[tarfile.TarInfo] = []
    part_members: list[tarfile.TarInfo] = []
    for member in members:
        parts = PurePosixPath(member.name).parts
        if not member.isfile() or not member.name.endswith(".json"):
            continue
        if "session_diff" in parts:
            continue
        if "session" in parts:
            data = _read_json(archive.extractfile(member).read())
            sessions[data.get("id") or Path(member.name).stem] = data
        elif "message" in parts:
            message_members.append(member)
        elif "part" in parts:
            part_members.append(member)
    if not sessions:
        raise LegacyStoreError(f"no session files in {path.name}")
    return _assemble(
        sessions,
        messages=_group_stream(archive, message_members),
        parts=_group_stream(archive, part_members),
    )


def _read_json(payload: bytes | None) -> dict:
    if not payload:
        return {}
    try:
        return json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LegacyStoreError(f"malformed JSON in the legacy store: {exc}") from exc


def _group(paths) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for p in paths:
        # message/<sessionID>/<messageID>.json, part/<messageID>/<partID>.json
        grouped.setdefault(p.parent.name, []).append(_read_json(p.read_bytes()))
    return grouped


def _group_stream(archive: tarfile.TarFile, members: list[tarfile.TarInfo]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for member in members:
        key = Path(member.name).parent.name
        grouped.setdefault(key, []).append(_read_json(archive.extractfile(member).read()))
    return grouped


# ---------------------------------------------------------------------------
# sqlite v1 (and hybrid) stores
# ---------------------------------------------------------------------------

_SESSION_COUNTERS = ("cost", "tokens_input", "tokens_output", "tokens_reasoning",
                     "tokens_cache_read", "tokens_cache_write")


def _load_sqlite(path: Path) -> list[dict]:
    """Read a v1 SQLite store. A hybrid store contributes only its v1 rows.

    When the same database already has `session_v2`, those sessions are the
    report's own rows, so only the v1 sessions missing from it are legacy. That
    is what makes a migrated-in-place store safe to pass as its own legacy path.
    """
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "session" not in tables:
            raise LegacyStoreError(f"no v1 session table in {path.name}")
        columns = {r[1] for r in con.execute("pragma table_info(session)")}
        if "id" not in columns:
            raise LegacyStoreError(f"session table in {path.name} has no id")
        hybrid = "session_v2" in tables
        skip = "s.id NOT IN (SELECT id FROM session_v2)" if hybrid else "1"
        counters = all(c in columns for c in _SESSION_COUNTERS)

        def col(name: str, alias: str | None = None) -> str:
            label = alias or name
            return f"s.{name} AS {label}" if name in columns else f"NULL AS {label}"

        select = ", ".join([
            "s.id AS id", col("directory"), col("time_created"), col("model"),
            *[col(c) for c in _SESSION_COUNTERS],
        ])
        sessions = con.execute(
            f"SELECT {select} FROM session s WHERE {skip}").fetchall()
        names = ["id", "directory", "time_created", "model", *_SESSION_COUNTERS]
        records = []
        for row in sessions:
            values = dict(zip(names, row, strict=True))
            parts = _sqlite_parts(con, values["id"], tables)
            if counters:
                cost = float(values["cost"] or 0.0)
                token_values = {k: int(values[f"tokens_{k}"] or 0)
                                for k in ("input", "output", "reasoning", "cache_read", "cache_write")}
                model = values["model"]
            else:
                cost, token_values, model = _from_messages(con, values["id"], tables)
            records.append({
                "id": values["id"],
                "directory": values["directory"] or "",
                "model": model,
                "cost": cost,
                "tokens_input": token_values["input"],
                "tokens_output": token_values["output"],
                "tokens_reasoning": token_values["reasoning"],
                "tokens_cache_read": token_values["cache_read"],
                "tokens_cache_write": token_values["cache_write"],
                "time_created": values["time_created"],
                "tools": parts["tools"],
                "compactions": parts["compactions"],
            })
        return records
    finally:
        con.close()


def _sqlite_parts(con: sqlite3.Connection, session_id: str, tables: set[str]) -> dict:
    tools: Counter[str] = Counter()
    compactions = 0
    if "part" in tables:
        for tool, calls in con.execute(
            """SELECT json_extract(data, '$.tool'), COUNT(*) FROM part
               WHERE session_id = ? AND json_extract(data, '$.type') = 'tool'
                 AND json_extract(data, '$.tool') IS NOT NULL
               GROUP BY 1""", (session_id,)):
            tools[str(tool)] += int(calls)
        via_part = con.execute(
            """SELECT COUNT(*) FROM part WHERE session_id = ?
               AND json_extract(data, '$.type') = 'compaction'""", (session_id,)).fetchone()[0]
    else:
        via_part = 0
    compactions = via_part
    if "message" in tables:
        # v1 stores also marked a compaction message; take the larger of the two
        # recordings rather than counting the same event twice.
        via_message = con.execute(
            """SELECT COUNT(*) FROM message WHERE session_id = ?
               AND json_extract(data, '$.mode') = 'compaction'""", (session_id,)).fetchone()[0]
        compactions = max(compactions, via_message)
    return {"tools": dict(tools), "compactions": int(compactions)}


def _from_messages(con: sqlite3.Connection, session_id: str,
                   tables: set[str]) -> tuple[float, dict, str | None]:
    """Older v1 stores have no session counters; sum the assistant messages."""
    if "message" not in tables:
        raise LegacyStoreError(
            f"session {session_id}: no session counters and no message table to derive them"
        )
    totals = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
    cost = 0.0
    model = None
    model_at = -1
    for (data,) in con.execute(
            """SELECT data FROM message WHERE session_id = ?
               AND json_extract(data, '$.role') = 'assistant'""", (session_id,)):
        try:
            message = json.loads(data or "{}")
        except json.JSONDecodeError as exc:
            raise LegacyStoreError(
                f"session {session_id}: malformed message JSON") from exc
        values, message_cost = _message_counters(message, session_id)
        for key, value in values.items():
            totals[key] += value
        cost += message_cost
        created = int((message.get("time") or {}).get("created") or 0)
        if message.get("modelID") and created >= model_at:
            model = json.dumps({"id": message["modelID"],
                                "providerID": message.get("providerID") or ""})
            model_at = created
    return cost, totals, model




_COUNTER_KEYS = ("input", "output", "reasoning")


def _message_counters(message: dict, session_id: str) -> tuple[dict, float]:
    """Require cost and all five counters. Missing values are refused, not zeroed."""
    tokens = message.get("tokens")
    if not isinstance(tokens, dict) or message.get("cost") is None:
        raise LegacyStoreError(
            f"session {session_id}: assistant message is missing cost or token counters"
        )
    for key in _COUNTER_KEYS:
        if tokens.get(key) is None:
            raise LegacyStoreError(
                f"session {session_id}: assistant message has no `{key}` token count"
            )
    cache = tokens.get("cache")
    if not isinstance(cache, dict) or cache.get("read") is None or cache.get("write") is None:
        raise LegacyStoreError(
            f"session {session_id}: assistant message has no cache read/write count"
        )
    return {
        "input": int(tokens["input"]),
        "output": int(tokens["output"]),
        "reasoning": int(tokens["reasoning"]),
        "cache_read": int(cache["read"]),
        "cache_write": int(cache["write"]),
    }, float(message["cost"])

# ---------------------------------------------------------------------------
# normalization
# ---------------------------------------------------------------------------

def _assemble(sessions: dict[str, dict],
              messages: dict[str, list[dict]],
              parts: dict[str, list[dict]]) -> list[dict]:
    records = []
    for session_id, session in sessions.items():
        if not isinstance(session, dict):
            continue
        session_messages = messages.get(session_id, [])
        # Parts are filed by message id, so only that session's messages count.
        message_ids = {m.get("id") for m in session_messages}
        session_parts = [p for mid, items in parts.items() if mid in message_ids for p in items]
        records.append(_record(session_id, session, session_messages, session_parts))
    return records


def _record(session_id: str, session: dict, messages: list[dict], parts: list[dict]) -> dict:
    counters = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
    cost = 0.0
    model: dict | None = None
    model_at = -1

    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        values, message_cost = _message_counters(message, session_id)
        for key, value in values.items():
            counters[key] += value
        cost += message_cost
        created = int((message.get("time") or {}).get("created") or 0)
        if message.get("modelID") and created >= model_at:
            model = {"id": message["modelID"], "providerID": message.get("providerID") or ""}
            model_at = created

    tools: Counter[str] = Counter()
    compactions = 0
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "tool" and part.get("tool"):
            tools[str(part["tool"])] += 1
        elif part.get("type") == "compaction":
            compactions += 1

    # A compaction may also be a message marked with mode=compaction.
    compactions = max(
        compactions,
        sum(1 for m in messages if isinstance(m, dict) and m.get("mode") == "compaction"),
    )

    created = (session.get("time") or {}).get("created")
    return {
        "id": session_id,
        "directory": session.get("directory") or "",
        "model": json.dumps(model) if model else None,
        "cost": cost,
        "tokens_input": counters["input"],
        "tokens_output": counters["output"],
        "tokens_reasoning": counters["reasoning"],
        "tokens_cache_read": counters["cache_read"],
        "tokens_cache_write": counters["cache_write"],
        "time_created": created,
        "tools": dict(tools),
        "compactions": compactions,
    }
