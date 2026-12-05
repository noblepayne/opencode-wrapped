#!/usr/bin/env python3
"""Read the OpenCode store read-only and return the wrapped.json document.

Contract: contract.json. No writes, no migrations, no external deps.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _sql(name: str) -> str:
    """Read a named query. The queries are data: they define the contract."""
    return (SQL_DIR / f"{name}.sql").read_text()


DEFAULT_DB = Path.home() / ".local" / "share" / "opencode" / "opencode.db"
DB_PATH = str(Path(os.environ.get("OPENCODE_DB", str(DEFAULT_DB))).expanduser())

# Generic, self-describing tool names. Anything else (a custom MCP server name)
# can identify someone's setup, so share mode masks it.
PUBLIC_TOOLS = {
    "bash", "read", "write", "edit", "grep", "glob", "list", "task", "skill",
    "webfetch", "websearch", "todowrite", "todoread", "question", "patch",
    "multiedit", "codesearch", "ls", "apply_patch", "searxng_search",
    "searxng_read_url", "searxng_read_urls", "lsp", "shell", "generate",
    "execute", "subagent", "batch",
}

PUBLIC_PROVIDERS = {
    "opencode",
    "opencode-go",
    "openrouter",
    "anthropic",
    "openai",
    "google",
    "deepseek",
    "moonshotai",
    "qwen",
    "x-ai",
    "minimax",
    "z-ai",
    "tencent",
    "xiaomi",
    "meta",
    "mistral",
    "nvidia",
    "cohere",
    "amazon",
    "reflection",
    "stepfun",
    "thinkingmachines",
    "baidu",
    "liquid",
    "inclusionai",
    "particle-ai",
    "groq",
    "cerebras",
}
# Share-mode model labels are public only when the provider is on the allowlist
# above and the model id is a plain slug path (no spaces, no absolute paths).
_PUBLIC_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:-]+(?:/[A-Za-z0-9._:-]+)*$")


def _connect(db_path: str = DB_PATH) -> sqlite3.Connection:
    # Read-only URI. Never write, never migrate.
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_model(model_json: str | None) -> dict:
    """Return a normalized {'id': str, 'providerID': str} dict.

    Malformed JSON, non-dict JSON, or any non-string id/providerID value is
    treated as provider unknown + model id empty (never raises). This keeps
    aggregation stable and routes the row to the "other" source bucket.
    """
    if not model_json:
        return {}
    try:
        obj = json.loads(model_json)
    except (TypeError, ValueError):
        return {}
    if not isinstance(obj, dict):
        return {}

    # Coerce: id and providerID must be strings. A present non-string value is
    # malformed (e.g. {"id": 42}) and must not crash or leak into labels.
    # Return empty so callers treat it as provider unknown / model id empty.
    for key in ("id", "providerID"):
        if key in obj and not isinstance(obj[key], str):
            return {}

    mid = obj.get("id")
    provider = obj.get("providerID")
    return {
        "id": mid if isinstance(mid, str) else "",
        "providerID": provider if isinstance(provider, str) else "",
    }


LOCAL_PROVIDERS = ("local", "thunder", "muse", "ollama", "lmstudio", "vllm", "llamacpp")


def _is_local_provider(provider: str) -> bool:
    """A local endpoint has no billing lane."""
    p = (provider or "").lower()
    return bool(p) and any(token in p for token in LOCAL_PROVIDERS)


def _load_aliases(path: str | None) -> dict[tuple[str, str], str]:
    """Map (provider, alias) -> modelID from an OpenCode config, best effort.

    The store records whatever name was used, so a config alias such as
    "workhorse" is indistinguishable from a model. Dereferencing it makes the
    model count and the per-model totals mean the same thing on any machine,
    and keeps local naming out of a shareable artifact.
    """
    if not path:
        return {}
    try:
        cfg = json.loads(Path(path).expanduser().read_text())
    except (OSError, ValueError):
        return {}
    out: dict[tuple[str, str], str] = {}
    for block in ("providers", "provider"):
        for prov, pv in (cfg.get(block) or {}).items():
            if not isinstance(pv, dict):
                continue
            for name, spec in (pv.get("models") or {}).items():
                mid = spec.get("modelID") if isinstance(spec, dict) else None
                if isinstance(mid, str) and mid:
                    out[(prov, name)] = mid
    return out


def _classify_source(model_json: str | None, cost: float) -> str:
    """Classify by what OpenCode records, not by guessing at provider deals.

    The store carries two facts we can trust: `cost` (what OpenCode accounted for
    the session) and `providerID`. Everything else is a guess, so the rules use
    only those two, in this order:

    local     - a local inference endpoint (mine, no billing)
    allowance - the OpenCode Go subscription lane, when a cost was recorded
    paid      - a recorded cost on any other provider; cash or credit balance is
                not knowable from the store, so this says "charged", not "cash"
    free      - no recorded cost, so nothing was charged
    unknown   - model metadata unusable, so we cannot even name the provider

    A provider-specific "openrouter = cash" or "id contains free = free" rule is
    deliberately absent: cost already encodes both, and it generalises to
    providers this tool has never heard of.
    """
    obj = _parse_model(model_json)
    provider = obj.get("providerID") or ""

    if _is_local_provider(provider):
        return "local"
    if provider == "opencode-go" and cost > 0:
        return "allowance"
    if cost > 0:
        return "paid"
    if obj and (obj.get("id") or provider):
        return "free"
    return "unknown"


def _share(n: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(n / total, 3)


def _local_year(ts_ms) -> int | None:
    """Local calendar year of a session timestamp, or None when absent."""
    if ts_ms is None:
        return None
    return datetime.fromtimestamp(int(ts_ms) / 1000).year


def _longest_streak(active_days: list[str]) -> int:
    """Longest run of consecutive active local days (YYYY-MM-DD strings)."""
    if not active_days:
        return 0
    from datetime import date, timedelta

    days = sorted({date.fromisoformat(d) for d in active_days})
    best = 1
    cur = 1
    for i in range(1, len(days)):
        if days[i] - days[i - 1] == timedelta(days=1):
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 1
    return best


def build(share_safe: bool = False, year: int | None = None, all_time: bool = False,
          include_cost: bool = False, config_path: str | None = None,
          strict: bool = False, masks: list[str] | None = None,
          legacy: list[dict] | None = None) -> dict:
    """Build the report for one calendar year (default) or the whole store.

    The default year is the one the most recent session falls in, so an archived
    store still reports something sensible rather than the wall clock's year.
    """
    aliases = _load_aliases(config_path)
    conn = _connect()
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "session_v2" not in tables:
        conn.close()
        if "session" in tables:
            raise RuntimeError(
                "this looks like an OpenCode v1 store; the main database needs the v2 "
                "schema, and the v1 store can be merged with --legacy-store PATH"
            )
        raise RuntimeError("no OpenCode session tables found in this database")
    try:
        rows = list(conn.execute(_sql("sessions")).fetchall())

        # Tools and compactions move between tables across store eras:
        #   v1      `part` / `message`            (data.tool, data.mode)
        #   v2      `session_message`             (content[].name, summary)
        #   v2 late `session_part`                (data.name)
        # A year view must not report another year's counts, so every source is
        # per session and merged after the scope filter. Missing tables are the
        # normal v1/v2 split, not an error.
        per_session_tools = [
            (source, list(conn.execute(_sql(query)).fetchall()))
            for source, query in (
                ("part", "tools"),
                ("session_message", "tools_message"),
                ("session_part", "tools_session_part"),
            )
            if source in tables
        ]
        per_session_compactions = [
            (source, list(conn.execute(_sql(query)).fetchall()))
            for source, query in (
                ("message", "compactions"),
                ("session_message", "compactions_message"),
            )
            if source in tables
        ]
    finally:
        conn.close()

    # A v1 file store is a second history, not a second copy: its ids do not
    # appear in session_v2. If one does (a store migrated in place), v2 wins,
    # because that row is the same session and usually includes later messages.
    legacy_rows: list[dict] = []
    if legacy:
        # v2 wins a shared id, and two legacy sources may describe the same
        # session (a file store plus a hybrid database), so keep the first.
        seen = {r["id"] for r in rows}
        for r in legacy:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            legacy_rows.append(r)
        rows = rows + legacy_rows

    # ---- scope: default is the current calendar year of the newest session
    if all_time:
        scope_mode, scope_year = "all", None
    else:
        scope_year = (
            int(year)
            if year is not None
            else max(
                (y for y in (_local_year(r["time_created"]) for r in rows) if y is not None),
                default=datetime.now().year,
            )
        )
        scope_mode = "year"
        rows = [r for r in rows if _local_year(r["time_created"]) == scope_year]

    scope_ids = {r["id"] for r in rows}

    tool_sources_legacy: dict[tuple[str, str], int] = {}
    compactions_legacy: dict[str, int] = {}

    # Legacy rows arrive pre-aggregated. Add them as another source so the same
    # per-session max applies: a store passed twice cannot double count.
    for r in legacy_rows:
        if r["id"] not in scope_ids:
            continue
        for tool, calls in (r.get("tools") or {}).items():
            tool_sources_legacy.setdefault((r["id"], str(tool)), int(calls))
        compactions_legacy[r["id"]] = int(r.get("compactions") or 0)

    # v1 and v2 hold the same migrated compactions, so the larger count wins.
    # Summing would double every session that existed before the migration.
    compaction_counts: dict[str, dict[str, int]] = defaultdict(dict)
    for sid, count in compactions_legacy.items():
        if sid in scope_ids:
            compaction_counts[sid]["legacy"] = count
    for source, source_rows in per_session_compactions:
        for r in source_rows:
            sid = r["session_id"]
            if sid in scope_ids:
                compaction_counts[sid][source] = int(r["compactions"] or 0)
    compactions = 0
    sessions_compacted = 0
    for counts in compaction_counts.values():
        total = max(counts.values(), default=0)
        if total:
            compactions += total
            sessions_compacted += 1

    # Same rule for tools: `part` and `session_message` describe one migrated
    # period (take the larger), and `session_part` is a later era (add it).
    tool_sources: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
    for (sid, tool), calls in tool_sources_legacy.items():
        if sid in scope_ids:
            tool_sources[(sid, tool)]["legacy"] = calls
    for source, source_rows in per_session_tools:
        for r in source_rows:
            sid = r["session_id"]
            if sid in scope_ids:
                tool_sources[(sid, str(r["tool"]))][source] = int(r["calls"] or 0)

    tool_calls: Counter[str] = Counter()
    for (_sid, tool), counts in tool_sources.items():
        migrated = max(
            counts.get("part", 0),
            counts.get("session_message", 0),
            counts.get("legacy", 0),
        )
        total = migrated + counts.get("session_part", 0)
        if total:
            tool_calls[tool] += total

    total_sessions = 0
    total_input = 0
    total_output = 0
    total_reasoning = 0
    total_cache_read = 0
    total_cache_write = 0
    total_cost = 0.0

    model_ids: set[str] = set()
    by_source: dict[str, dict[str, float | int]] = {
        "allowance": {"tokens": 0, "notional_cost": 0.0},
        "free": {"tokens": 0, "notional_cost": 0.0},
        "paid": {"tokens": 0, "notional_cost": 0.0},
        "local": {"tokens": 0, "notional_cost": 0.0},
        "unknown": {"tokens": 0, "notional_cost": 0.0},
    }
    model_tokens: dict[str, int] = defaultdict(int)          # model id -> tokens
    model_providers: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    model_identity: dict[str, set[tuple[str, str]]] = defaultdict(set)  # id -> {(provider, model id)}
    project_tokens: dict[str, int] = defaultdict(int)
    month_counts: Counter[str] = Counter()
    day_counts: Counter[str] = Counter()
    hour_counts: Counter[int] = Counter()

    min_day: str | None = None
    max_day: str | None = None

    for r in rows:
        total_sessions += 1
        inp = int(r["tokens_input"] or 0)
        out = int(r["tokens_output"] or 0)
        rea = int(r["tokens_reasoning"] or 0)
        cr = int(r["tokens_cache_read"] or 0)
        cw = int(r["tokens_cache_write"] or 0)
        cost = float(r["cost"] or 0.0)
        tok = inp + out + rea + cr + cw

        total_input += inp
        total_output += out
        total_reasoning += rea
        total_cache_read += cr
        total_cache_write += cw
        total_cost += cost

        model_json = r["model"]
        obj = _parse_model(model_json)
        mid = obj.get("id") or ""
        provider = obj.get("providerID") or ""
        # Dereference a config alias to the model it points at.
        mid = aliases.get((provider, mid), mid)
        if mid:
            model_ids.add(mid)

        source = _classify_source(model_json, cost)
        by_source[source]["tokens"] = int(by_source[source]["tokens"]) + tok
        by_source[source]["notional_cost"] = float(by_source[source]["notional_cost"]) + cost

        # One row per model, not per (provider, model): the same model on two
        # lanes is one model doing one job, and counting it twice inflates the
        # inventory. The provider split is kept as detail.
        label = mid or "unknown"
        model_tokens[label] += tok
        if mid:
            model_providers[label][provider or "unknown"] += tok
        model_identity[label].add((provider, mid))

        # Basename, not the full path: a path leaks a home directory and a
        # username into anything shared, and the leaf is the readable part.
        directory = r["directory"] or "(unknown)"
        # A store written on Windows must still reduce to a basename here.
        leaf = (
            PureWindowsPath(directory).name
            if "\\" in directory
            else Path(directory).name
        )
        project_tokens[leaf or directory] += tok

        ts_ms = r["time_created"]
        if ts_ms is not None:
            dt = datetime.fromtimestamp(int(ts_ms) / 1000)  # local
            day = dt.date().isoformat()
            day_counts[day] += 1
            month_counts[dt.strftime("%Y-%m")] += 1
            hour_counts[dt.hour] += 1
            if min_day is None or day < min_day:
                min_day = day
            if max_day is None or day > max_day:
                max_day = day

    total_tokens = total_input + total_output + total_reasoning + total_cache_read + total_cache_write

    # A range exists only if some session carried a timestamp. With none, the
    # field is omitted: a fabricated one-day range would leak today's date into
    # a report about another year.
    range_days = None
    if min_day is not None and max_day is not None:
        range_days = (
            datetime.fromisoformat(max_day).date() - datetime.fromisoformat(min_day).date()
        ).days + 1

    active_days = len(day_counts)
    streak = _longest_streak(list(day_counts.keys()))

    busiest_day_date = None
    busiest_count = 0
    if day_counts:
        # Highest count, then earliest date on a tie, so the output is deterministic.
        max_count = max(day_counts.values())
        busiest_day_date = min(d for d, c in day_counts.items() if c == max_count)
        busiest_count = day_counts[busiest_day_date]

    peak_hour = None
    if hour_counts:
        max_h_count = max(hour_counts.values())
        # tie: earliest hour
        peak_hour = min(h for h, c in hour_counts.items() if c == max_h_count)

    source_order = [
        ("allowance", "Allowance"),
        ("free", "Free"),
        ("paid", "Paid"),
        ("local", "Local"),
        ("unknown", "Unknown"),
    ]
    by_source_list = []
    for key, label in source_order:
        tokens = int(by_source[key]["tokens"])
        by_source_list.append(
            {
                "key": key,
                "label": label,
                "tokens": tokens,
                "share": _share(tokens, total_tokens),
                "notional_cost": round(float(by_source[key]["notional_cost"]), 2),
            }
        )

    # top_models: sorted by tokens desc, then label asc for stability
    top_models = []
    redacted_index = 0
    for label, tokens in sorted(model_tokens.items(), key=lambda kv: (-kv[1], kv[0]))[:10]:
        out_label = label
        if share_safe:
            # Public only if every provider that served it is public.
            pairs = model_identity.get(label) or {("", "")}
            is_public = all(
                provider in PUBLIC_PROVIDERS
                and bool(mid)
                and bool(_PUBLIC_MODEL_ID_RE.match(mid))
                for provider, mid in pairs
            )
            if not is_public:
                redacted_index += 1
                out_label = f"private-model-{redacted_index}"
        entry = {
            "model": out_label,
            "tokens": int(tokens),
            "share": _share(int(tokens), total_tokens),
        }
        # Provider names are personal data too (a self-hosted lane can identify
        # someone), so the split is public-mode detail only.
        if not (share_safe and strict):
            entry["providers"] = [
                {
                    "provider": (
                        provider if (not share_safe or provider in PUBLIC_PROVIDERS) else "private"
                    ),
                    "tokens": int(count),
                }
                for provider, count in sorted(
                    (model_providers.get(label) or {}).items(), key=lambda kv: (-kv[1], kv[0])
                )
                if count
            ]
        top_models.append(entry)

    # top_projects: sorted by tokens desc, then label asc
    project_items = sorted(project_tokens.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    # --mask hides named repositories while still showing that they exist and
    # how much they cost in tokens. Shell-style globs, matched on the basename.
    patterns = [m.lower() for m in (masks or []) if m.strip()]
    top_projects = []
    masked_index = 0
    for i, (label, tokens) in enumerate(project_items, start=1):
        if share_safe:
            out_label = f"project-{i}"
        elif patterns and any(fnmatch.fnmatchcase(label.lower(), pat) for pat in patterns):
            masked_index += 1
            out_label = f"private-project-{masked_index}"
        else:
            out_label = label
        top_projects.append({"label": out_label, "tokens": int(tokens)})

    months = [
        {"month": month, "sessions": int(month_counts[month])}
        for month in sorted(month_counts.keys())
    ]

    doc = {
        "schema": 1,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "share_safe": bool(share_safe),
    }
    if share_safe:
        doc["redacted"] = True
    doc.update({
        "scope": (
            {"mode": scope_mode} if scope_year is None
            else {"mode": scope_mode, "year": scope_year}
        ),
        "totals": {
            "sessions": int(total_sessions),
            "active_days": int(active_days),
            "streak_days": int(streak),
            "models": int(len(model_ids)),
            "tokens": int(total_tokens),
            "input": int(total_input),
            "output": int(total_output),
            "reasoning": int(total_reasoning),
            "cache_read": int(total_cache_read),
            "cache_write": int(total_cache_write),
            "cache_share": _share(total_cache_read, total_tokens),
            "tool_calls": int(sum(tool_calls.values())),
            "compactions": compactions,
            "sessions_compacted": sessions_compacted,
            "notional_cost": round(total_cost, 2),
        },
        "top_models": top_models,
        "top_projects": top_projects,
        "months": months,
        "days": [
            {"date": day, "sessions": int(count)}
            for day, count in sorted(day_counts.items())
        ],
        "tools": [
            {
                "name": (
                    f"custom-tool-{index}"
                    if share_safe and (strict or name not in PUBLIC_TOOLS)
                    else name
                ),
                "calls": int(calls),
            }
            for index, (name, calls) in enumerate(
                sorted(tool_calls.items(), key=lambda kv: (-kv[1], kv[0]))[:10], start=1
            )
        ],
    })
    if include_cost:
        doc["by_source"] = by_source_list

    # Optional keys are omitted, never null: absence is the only way this
    # document says "unknown". See contract.json.
    if range_days is not None:
        doc["range"] = {"start": min_day, "end": max_day, "days": int(range_days)}
    if busiest_day_date is not None:
        doc["busiest_day"] = {"date": busiest_day_date, "sessions": int(busiest_count)}
    if peak_hour is not None:
        doc["peak_hour"] = int(peak_hour)
    return doc


def main() -> None:
    parser = argparse.ArgumentParser(description="Emit OpenCode wrapped stats JSON.")
    parser.add_argument("--share", action="store_true", help="Redact project labels (share_safe).")
    args = parser.parse_args()
    doc = build(share_safe=args.share)
    print(json.dumps(doc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
