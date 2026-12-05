#!/usr/bin/env python3
"""opencode-wrapped HTML renderer.

Single-file, stdlib-only renderer for the ``wrapped.json`` document defined in
contract.json: one complete HTML page with inline CSS, a 1200x675 share card and a
readable rest-of-year section. No external requests, no JavaScript.

    python3 src/render_html.py < wrapped.json > wrapped.html
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from html import escape

# ---------------------------------------------------------------------------
# defensive readers -- every field is optional as far as the renderer knows
# ---------------------------------------------------------------------------

def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _records(value) -> list:
    """List entries that are objects, dropping anything malformed."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = value
    else:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
    # NaN and infinities survive float() and would render as "nan%" or a
    # full-width segment; treat them as absent, as the text renderer does.
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _int(value):
    number = _number(value)
    return int(number) if number is not None else None


def _float(value):
    number = _number(value)
    return float(number) if number is not None else None


# ---------------------------------------------------------------------------
# formatting
# ---------------------------------------------------------------------------

def _escape(value) -> str:
    """Escape text for HTML.

    This module must not be named html.py: that shadows the stdlib for anything
    importing it with src/ on sys.path.
    """
    return escape("" if value is None else str(value))


def _fmt_int(value) -> str:
    number = _int(value)
    return f"{number:,}" if number is not None else "n/a"


def _fmt_tokens(value) -> str:
    number = _int(value)
    if number is None:
        return "n/a"
    sign = "-" if number < 0 else ""
    number = abs(number)
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if number >= size:
            return f"{sign}{number / size:.1f}{suffix}"
    return f"{sign}{number}"


def _fmt_share(value) -> str:
    number = _float(value)
    return f"{number * 100:.1f}%" if number is not None else "n/a"


def _fmt_money(value) -> str:
    number = _float(value)
    return f"${number:,.2f}" if number is not None else "n/a"


def _fmt_hour(value):
    hour = _int(value)
    if hour is None or not 0 <= hour <= 23:
        return None
    return f"{hour:02d}:00"


def _pct(value, scale=100.0) -> float:
    number = _float(value)
    if number is None:
        return 0.0
    return max(0.0, min(scale, number * scale))


def _bar_pct(value, peak) -> float:
    number = _float(value)
    top = _float(peak)
    if number is None or not top or top <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * number / top))


def _scope_label(doc: dict) -> str:
    scope = _dict(doc.get("scope"))
    if scope.get("mode") == "all":
        return "all time"
    year = _int(scope.get("year"))
    return str(year) if year is not None else ""


def _card_header(doc: dict) -> str:
    rng = _dict(doc.get("range"))
    parts = []
    label = _scope_label(doc)
    if not label and rng.get("start") and rng.get("end"):
        parts.append(f"{_escape(rng.get('start'))} &rarr; {_escape(rng.get('end'))}")
    totals = _dict(doc.get("totals"))
    days = _int(rng.get("days"))
    if label and not _int(totals.get("sessions")):
        parts.append("no sessions")
    elif days is not None and days > 0:
        parts.append(f"{_escape(_fmt_int(days))} days")
    when = " &middot; ".join(parts)
    year = f'<span class="brand-year">{_escape(label)}</span>' if label else ""
    return (
        '<header class="card-head">'
        f'<div class="brand"><span class="brand-mark"></span>opencode wrapped{year}</div>'
        f'<div class="range">{when}</div>'
        "</header>"
    )


def _card_projects(doc: dict) -> str:
    """Where the year went, by repository. Only rendered when asked.

    The flag is refused with --share, so this block only shows labels the
    author chose to publish.
    """
    projects = _records(doc.get("top_projects"))[:3]
    if not projects:
        return ""
    rows = []
    for item in projects:
        rows.append(
            '<li>'
            f'<span class="pj-name">{_escape(item.get("label") or "?")}</span>'
            f'<span class="pj-tokens">{_escape(_fmt_tokens(item.get("tokens")))}</span>'
            "</li>"
        )
    return (
        '<div class="card-projects">'
        '<div class="kicker">top projects <span class="kicker-unit">tokens</span></div>'
        f'<ol class="project-list">{"".join(rows)}</ol>'
        "</div>"
    )


def _lead(doc: dict, projects: bool = False) -> str:
    """One dominant figure, then the supporting numbers as a single line."""
    totals = _dict(doc.get("totals"))
    tokens = _fmt_tokens(totals.get("tokens"))
    models = _fmt_int(totals.get("models"))
    calls = _fmt_int(totals.get("tool_calls"))
    note = []
    if models:
        note.append(f"{_escape(models)} models")
    if calls:
        note.append(f"{_escape(calls)} tool calls")
    return (
        '<section class="lead">'
        '<div class="lead-tokens">'
        '<div class="lead-figure">'
        f'<span class="lead-num">{_escape(tokens)}</span>'
        '<span class="lead-unit">tokens</span>'
        "</div>"
        f'<div class="lead-note">{" &middot; ".join(note)}</div>'
        f"{_cache_block(totals)}"
        f"{_card_projects(doc) if projects else ''}"
        f"{_heatmap(doc)}"
        "</div>"
        f"{_card_right(doc)}"
        "</section>"
    )


def _cache_block(totals: dict) -> str:
    share = _float(totals.get("cache_share")) or 0.0
    if not share:
        return ""
    return (
        '<div class="cache-block">'
        '<div class="kicker">cache reads</div>'
        f'<div class="cache-bar"><i style="width:{max(0.0, min(1.0, share)) * 100:.1f}%"></i></div>'
        f'<div class="cache-note">{_escape(_fmt_share(share))} of tokens are cache reads, '
        f'{_escape(_fmt_tokens(totals.get("cache_read")))} of '
        f'{_escape(_fmt_tokens(totals.get("tokens")))}</div>'
        "</div>"
    )


def _card_right(doc: dict) -> str:
    """Model and tool shares for the right column; both are observed counts."""
    models = _records(doc.get("top_models"))[:5]
    tools = _records(doc.get("tools"))[:5]

    model_block = ""
    if models:
        rows = []
        for m in models:
            share = _float(m.get("share")) or 0.0
            raw = str(m.get("model") or "unknown")
            # OpenRouter-style ids carry a vendor prefix; opencode-go ids do not.
            # Showing the prefix only where the model name does not already say
            # it keeps one row from looking namespaced when its neighbours are
            # not. A prefix that adds information (a self-hosted namespace) stays,
            # dimmed, so the row still reads as a different route.
            parts = raw.split("/")
            leaf = parts[-1]
            prov = "/".join(parts[:-1])
            if prov and prov.split("/")[-1].lower() not in leaf.lower():
                name = (
                    f'<span class="ml-prov">{_escape(prov)}/</span>'
                    f'<span class="ml-leaf">{_escape(leaf)}</span>'
                )
            else:
                name = f'<span class="ml-leaf">{_escape(leaf)}</span>'
            # Width is the share itself: a 11.5% bar next to "11.5%" reads the
            # same way it measures. Scaling to the leader made a small bar look
            # like a large part of the whole.
            width = max(0.8, min(100.0, share * 100.0))
            rows.append(
                '<li>'
                f'<span class="ml-name">{name}</span>'
                f'<span class="ml-bar"><i style="width:{width:.1f}%"></i></span>'
                f'<span class="ml-pct">{_escape(_fmt_tokens(m.get("tokens")))} &middot; '
                f'{_escape(_fmt_share(share))}</span>'
                "</li>"
            )
        model_block = (
            '<div class="block">'
            '<div class="kicker">top models <span class="kicker-unit">tokens &middot; share</span></div>'
            f'<ol class="model-list">{"".join(rows)}</ol>'
            "</div>"
        )

    tool_block = ""
    if tools:
        total_calls = _int(_dict(doc.get("totals")).get("tool_calls")) or 0
        rows = []
        for t in tools:
            calls = _int(t.get("calls")) or 0
            share = (calls / total_calls) if total_calls else 0.0
            width = max(0.8, min(100.0, share * 100.0))
            rows.append(
                '<li>'
                f'<span class="tl-name">{_escape(t.get("name") or "unknown")}</span>'
                f'<span class="tl-bar"><i style="width:{width:.1f}%"></i></span>'
                f'<span class="tl-calls">{_escape(_fmt_int(calls))}</span>'
                "</li>"
            )
        tool_block = (
            '<div class="block tools-block">'
            '<div class="kicker">top tools <span class="kicker-unit">calls</span></div>'
            f'<ol class="tool-list">{"".join(rows)}</ol>'
            "</div>"
        )

    if not model_block and not tool_block:
        return '<div class="lead-models"></div>'
    return f'<div class="lead-models">{model_block}{tool_block}</div>'


def _heatmap(doc: dict) -> str:
    """Every active day as a cell, weeks as columns, Monday-first.

    GitHub's calendar layout. Intensity is sessions that day, bucketed by
    quartile over active days.
    """
    days = _records(doc.get("days"))
    if not days:
        return ""
    counts = {}
    for entry in days:
        stamp = str(entry.get("date") or "")
        if len(stamp) == 10:
            counts[stamp] = _int(entry.get("sessions")) or 0
    if not counts:
        return ""

    first = min(counts)
    last = max(counts)
    start = date.fromisoformat(first)
    end = date.fromisoformat(last)
    # Start on the Monday of the first week so rows are weekdays.
    start -= timedelta(days=start.weekday())
    # Quartiles over active days: a linear scale puts almost every day in the
    # palest bucket when one outlier day dominates.
    active_counts = sorted(v for v in counts.values() if v > 0)
    if active_counts:
        def pick(q: float) -> int:
            return active_counts[min(len(active_counts) - 1, int(len(active_counts) * q))]

        t1, t2, t3 = pick(0.25), pick(0.5), pick(0.75)
    else:
        t1 = t2 = t3 = 0

    cells = []
    day = start
    while day <= end:
        key = day.isoformat()
        count = counts.get(key)
        if key < first or key > last:
            level = "empty"
        elif not count:
            level = "zero"
        elif count <= t1:
            level = "l1"
        elif count <= t2:
            level = "l2"
        elif count <= t3:
            level = "l3"
        else:
            level = "l4"
        cells.append(
            f'<span class="hm-cell hm-{level}" title="{_escape(key)}'
            + (f" &middot; {count} sessions" if count else "")
            + '"></span>'
        )
        day += timedelta(days=1)

    # One label per month, placed on the week column where that month starts.
    labels = []
    seen_month = None
    week = start
    while week <= end:
        # Midweek, not Monday: a week starting Nov 30 still belongs to December.
        month = (week + timedelta(days=3)).strftime("%b")
        labels.append(month if month != seen_month else "")
        seen_month = month
        week += timedelta(days=7)

    active = sum(1 for v in counts.values() if v)
    return (
        '<section class="heatmap">'
        f'<div class="kicker">every day <span class="kicker-unit">{_escape(_fmt_int(active))} active</span></div>'
        f'<div class="hm-grid">{"".join(cells)}</div>'
        f'<div class="hm-months">'
        + "".join(f'<span>{_escape(label)}</span>' for label in labels)
        + "</div>"
        "</section>"
    )


SOURCE_COLOURS = {
    "allowance": "var(--src-allowance)",
    "free": "var(--src-free)",
    "paid": "var(--src-paid)",
    "local": "var(--src-local)",
    "unknown": "var(--src-other)",
}


def _source_colour(key) -> str:
    return SOURCE_COLOURS.get(str(key or ""), "var(--src-other)")


def _source_split(doc: dict, total_tokens) -> str:
    sources = _records(doc.get("by_source"))
    total = _fmt_tokens(total_tokens) if _int(total_tokens) is not None else None
    meta = f'<span class="meta">{_escape(total)} total</span>' if total else ""
    head = (
        '<div class="split-head">'
        '<span class="kicker">where the tokens came from</span>'
        f"{meta}"
        "</div>"
    )
    if not sources:
        # Absent, not empty: without --cost there is no split to show, and an
        # empty section with a caption would be noise.
        return ""

    has_notional = any(_float(src.get("notional_cost")) is not None for src in sources)
    segments = []
    rows = []
    for index, src in enumerate(sources):
        label = src.get("label") or src.get("key") or f"source {index + 1}"
        colour = _source_colour(src.get("key"))
        segments.append(
            f'<span class="seg" style="width:{_pct(src.get("share")):.2f}%;'
            f'background:{colour}" title="{_escape(label)}"></span>'
        )
        cells = (
            f'<td><span class="swatch" style="background:{colour}"></span>{_escape(label)}</td>'
            f'<td class="num">{_escape(_fmt_tokens(src.get("tokens")))}</td>'
            f'<td class="num">{_escape(_fmt_share(src.get("share")))}</td>'
        )
        if has_notional:
            cells += f'<td class="num dim">{_escape(_fmt_money(src.get("notional_cost")))}</td>'
        rows.append(f"<tr>{cells}</tr>")

    notional_head = '<th class="num">notional</th>' if has_notional else ""
    return (
        '<section class="split">'
        f"{head}"
        f'<div class="stack" role="img" aria-label="token split by source">{"".join(segments)}</div>'
        '<table class="split-table">'
        f'<thead><tr><th>source</th><th class="num">tokens</th><th class="num">share</th>{notional_head}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody>'
        "</table>"
        "</section>"
    )


def _card_footer(doc: dict) -> str:
    totals = _dict(doc.get("totals"))
    busiest = _dict(doc.get("busiest_day"))
    left = []
    sessions = _int(totals.get("sessions"))
    if sessions:
        left.append(f"{_escape(_fmt_int(sessions))} sessions")
    active = _int(totals.get("active_days"))
    if active:
        left.append(f"{_escape(_fmt_int(active))} active days")
    streak = _int(totals.get("streak_days"))
    if streak and streak > 1:
        left.append(f"{_escape(_fmt_int(streak))}-day streak")
    hour = _fmt_hour(doc.get("peak_hour"))
    if hour:
        left.append(f"peak {_escape(hour)} local")
    if busiest.get("date"):
        left.append(f"busiest {_escape(busiest.get('date'))}")
    if not left:
        return ""
    # The card is the shareable artifact, so it carries its own run line.
    command = (
        '<a class="cmd" href="https://github.com/noblepayne/opencode-wrapped">'
        '<span class="cmd-prompt">$</span> nix run github:noblepayne/opencode-wrapped</a>'
    )
    metrics = " <span class=\"dot\">&middot;</span> ".join(
        f"<span>{item}</span>" for item in left
    )
    return (
        '<footer class="card-foot">'
        f'<span class="metrics">{metrics}</span>'
        f"{command}"
        "</footer>"
    )


def card(doc: dict, projects: bool = False) -> str:
    """Return the 1200x675 share card as an HTML fragment.

    One dominant figure, the models and tools behind it, and the date range.
    Cost is an estimate and stays on the page behind --cost.
    """
    doc = _dict(doc)
    return (
        f'<div class="card{" has-projects" if projects else ""}" id="card">'
        f"{_card_header(doc)}"
        f"{_lead(doc, projects)}"
        f"{_card_footer(doc)}"
        "</div>"
    )


# ---------------------------------------------------------------------------
# rest of the year (readable page below the card)
# ---------------------------------------------------------------------------

def _panel(title: str, body: str, note: str = "") -> str:
    note_html = f'<span class="panel-note">{_escape(note)}</span>' if note else ""
    return (
        '<section class="panel">'
        f'<div class="panel-head"><h3>{_escape(title)}</h3>{note_html}</div>'
        f"{body}"
        "</section>"
    )


def _fact(value, label) -> str:
    return (
        '<div class="fact">'
        f'<div class="fact-num">{_escape(value)}</div>'
        f'<div class="fact-label">{_escape(label)}</div>'
        "</div>"
    )


def _facts(doc: dict) -> str:
    totals = _dict(doc.get("totals"))
    cells = []

    busiest = _dict(doc.get("busiest_day"))
    if busiest.get("date"):
        sessions = _int(busiest.get("sessions"))
        label = "busiest day"
        if sessions is not None:
            label = f"busiest day · {_fmt_int(sessions)} sessions"
        cells.append(_fact(busiest.get("date"), label))

    hour = _fmt_hour(doc.get("peak_hour"))
    if hour:
        cells.append(_fact(hour, "peak hour · local"))

    for key, label in (
        ("streak_days", "longest streak"),
        ("active_days", "active days"),
        ("sessions", "sessions"),
        ("compactions", "compactions"),
    ):
        value = _int(totals.get(key))
        if value is not None:
            cells.append(_fact(_fmt_int(value), label))

    if not cells:
        return ""
    return f'<div class="facts">{"".join(cells)}</div>'


def _months_panel(doc: dict) -> str:
    months = _records(doc.get("months"))
    if not months:
        return _panel("months", '<p class="empty">no monthly data</p>')
    peak = max((_float(month.get("sessions")) or 0.0) for month in months)
    rows = []
    for month in months:
        label = month.get("month") or "?"
        sessions = _int(month.get("sessions"))
        width = _bar_pct(sessions, peak)
        rows.append(
            '<li class="month-row">'
            f'<span class="month-label">{_escape(label)}</span>'
            f'<span class="month-bar"><span style="width:{width:.2f}%"></span></span>'
            f'<span class="month-val">{_escape(_fmt_int(sessions))}</span>'
            "</li>"
        )
    return _panel("months", f'<ul class="month-list">{"".join(rows)}</ul>')


def _rank_rows(items: list, name_key: str, with_share: bool) -> str:
    rows = []
    for item in items:
        name = item.get(name_key) or "unknown"
        cells = (
            f'<span class="rank-name mono" title="{_escape(name)}">{_escape(name)}</span>'
            f'<span class="rank-val">{_escape(_fmt_tokens(item.get("tokens")))}</span>'
        )
        if with_share:
            cells += f'<span class="rank-share">{_escape(_fmt_share(item.get("share")))}</span>'
        row_class = "rank-row" if with_share else "rank-row two"
        rows.append(f'<li class="{row_class}">{cells}</li>')
    return f'<ul class="rank-list">{"".join(rows)}</ul>'


def _tools_panel(doc: dict) -> str:
    tools = _records(doc.get("tools"))
    if not tools:
        return ""
    rows = "".join(
        f'<div class="rank-row two"><span class="rank-name">{_escape(t.get("name") or "?")}</span>'
        f'<span class="rank-share">{_escape(_fmt_int(t.get("calls")))}</span></div>'
        for t in tools[:10]
    )
    return _panel("tools", rows, "calls")


def _models_panel(doc: dict) -> str:
    models = _records(doc.get("top_models"))
    if not models:
        return _panel("top models", '<p class="empty">no model data</p>')
    # The provider split is page-only detail: the same model on two lanes is one
    # row on the card.
    rows = "".join(
        '<li class="rank-row"><span class="rank-name mono'
        + (" has-sub" if m.get("providers") else "")
        + '">'
        f'{_escape(m.get("model") or "?")}'
        + "".join(
            f'<span class="rank-sub">{_escape(p.get("provider") or "?")} '
            f'{_escape(_fmt_tokens(p.get("tokens")))}</span>'
            for p in (m.get("providers") or [])
        )
        + "</span>"
        f'<span class="rank-val">{_escape(_fmt_tokens(m.get("tokens")))}</span>'
        f'<span class="rank-share">{_escape(_fmt_share(m.get("share")))}</span></li>'
        for m in models[:10]
    )
    return _panel("top models", f'<ul class="rank-list">{rows}</ul>', "share")


def _projects_panel(doc: dict) -> str:
    projects = _records(doc.get("top_projects"))
    if not projects:
        return _panel("top projects", '<p class="empty">no project data</p>')
    redacted = bool(doc.get("share_safe")) or any(bool(p.get("redacted")) for p in projects)
    return _panel(
        "top projects",
        _rank_rows(projects, "label", with_share=False),
        "labels redacted" if redacted else "",
    )


def _rest_title(doc: dict) -> str:
    return "the rest of the record" if _dict(doc.get("scope")).get("mode") == "all" else "the rest of the year"


def _rest(doc: dict) -> str:
    return (
        '<section class="rest">'
        '<div class="rest-head">'
        f"<h2>{_rest_title(doc)}</h2>"
        "<p>Monthly sessions, top models and tools, and the token source split.</p>"
        "</div>"
        f"{_facts(doc)}"
        '<div class="panels">'
        f"{_months_panel(doc)}"
        f"{_models_panel(doc)}"
        f"{_tools_panel(doc)}"
        f"{_projects_panel(doc)}"
        "</div>"
        f"{_source_split(doc, _dict(doc.get('totals')).get('tokens'))}"
        "</section>"
    )


# ---------------------------------------------------------------------------
# stylesheet: inline, no external requests, no animation
# ---------------------------------------------------------------------------

_CSS = """
:root {
  --bg: #efece3;
  --panel: #f8f6ef;
  --panel-2: #f2efe6;
  --line: #d6d0c0;
  --line-soft: #e3ddd0;
  --ink: #1d241f;
  --muted: #4d635a;
  --dim: #5f6d66;
  --accent: #145c49;
  --mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  --sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;

  /* one colour per source, chosen for meaning rather than decoration:
     allowance is the settled base, free is growth, paid is the cost, local is
     a quiet gold, unknown is neutral grey */
  /* one secondary hue for data: the headline figure is the accent, bars are data */
  --data: #9c3f14;
  --src-allowance: #145c49;
  --src-free: #8fc7b0;
  --src-paid: #9c3f14;
  --src-local: #d7a84a;
  --src-other: #a9b3ad;
}

* { box-sizing: border-box; }

html { background: var(--bg); }

body {
  margin: 0;
  padding: 40px 0 72px;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--sans);
  font-size: 15px;
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}

body.card-only { padding: 0; background: var(--panel); }
body.card-only .page { width: 1200px; max-width: 1200px; }

.card-tools {
  display: flex;
  justify-content: flex-end;
  align-items: baseline;
  gap: 14px;
  margin-bottom: 12px;
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--dim);
}

.card-tools button {
  font: inherit;
  color: var(--ink);
  background: var(--panel-2);
  border: 1px solid var(--line);
  border-radius: 4px;
  padding: 5px 11px;
  cursor: pointer;
}

.card-tools button:hover { border-color: var(--accent); color: var(--accent); }
.card-tools button:disabled { color: var(--dim); cursor: default; }

@media print { .card-tools { display: none; } }

.page { width: 1200px; max-width: 100%; margin: 0 auto; }

/* ----- share card: exactly 1200x675 CSS pixels ----- */

.card {
  width: 1200px;
  height: 675px;
  margin: 0 auto;
  padding: 48px 60px 40px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
}

.card-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 24px;
  padding-bottom: 24px;
  border-bottom: 1px solid var(--line-soft);
}

.brand {
  display: flex;
  align-items: center;
  gap: 11px;
  font-family: var(--mono);
  font-size: 15px;
  letter-spacing: 0.02em;
}

.brand-mark { width: 9px; height: 18px; background: var(--accent); }

.brand-year { color: var(--dim); margin-left: 10px; letter-spacing: 0.06em; }

.range {
  font-family: var(--mono);
  font-size: 12.5px;
  color: var(--muted);
  white-space: nowrap;
}


.split-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
}

.kicker {
  font-family: var(--mono);
  font-size: 11.5px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
}

.kicker::before {
  content: "";
  display: inline-block;
  width: 7px;
  height: 7px;
  margin-right: 9px;
  background: var(--accent);
}

.meta { font-family: var(--mono); font-size: 12px; color: var(--dim); }

.stack {
  display: flex;
  height: 16px;
  background: var(--panel-2);
  border: 1px solid var(--line-soft);
  border-radius: 3px;
  overflow: hidden;
}

.seg { height: 100%; }

.split-table {
  width: 100%;
  margin-top: 10px;
  border-collapse: collapse;
  font-size: 13.5px;
}

.split-table th {
  padding: 6px 0 7px;
  border-bottom: 1px solid var(--line-soft);
  font-family: var(--mono);
  font-size: 10.5px;
  font-weight: 400;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  text-align: left;
  color: var(--dim);
}

.split-table td { padding: 9px 0; border-bottom: 1px solid var(--line-soft); }
.split-table tr:last-child td { border-bottom: 0; }

.split-table .num {
  text-align: right;
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.split-table .dim { color: var(--dim); }

.swatch {
  display: inline-block;
  width: 9px;
  height: 9px;
  margin-right: 10px;
  background: var(--accent);
}

.cmd { color: var(--dim); text-decoration: none; white-space: nowrap; }
.cmd-prompt { color: var(--data); }

.card-foot .metrics > span { white-space: nowrap; }
.card-foot .dot { color: var(--dim); margin: 0 6px; }

.card-foot {
  display: flex;
  justify-content: space-between;
  gap: 24px;
  flex-wrap: wrap;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--line-soft);
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--dim);
}

/* ----- rest of the year ----- */

.empty {
  margin: 16px 0 0;
  font-family: var(--mono);
  font-size: 12px;
  color: var(--dim);
}

.rest {
  width: 1200px;
  max-width: 100%;
  margin: 56px auto 0;
}

.rest-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 24px;
  flex-wrap: wrap;
  margin-bottom: 22px;
}

.rest-head h2 {
  margin: 0;
  font-size: 26px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.rest-head p { margin: 0; color: var(--muted); font-size: 13px; }

.lead {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 64px;
  padding: 40px 0 0;
  flex: 1;
  min-height: 0;
}

.lead-tokens { display: flex; flex-direction: column; min-height: 0; }
.lead-tokens .heatmap { margin-top: auto; }

.lead-figure { display: flex; align-items: baseline; gap: 12px; margin-top: 4px; }

.lead-unit {
  font-family: var(--mono);
  font-size: 19px;
  color: var(--muted);
  letter-spacing: 0.02em;
}

.kicker-unit {
  margin-left: 8px;
  letter-spacing: 0.04em;
  text-transform: none;
  color: var(--dim);
}

.lead-num {
  font-family: var(--sans);
  font-size: 104px;
  line-height: 0.9;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
  color: var(--accent);
}

.lead-note {
  margin-top: 16px;
  font-family: var(--mono);
  font-size: 13px;
  color: var(--muted);
  letter-spacing: 0.02em;
}

.lead-models { display: flex; flex-direction: column; min-height: 0; justify-content: space-between; }
.lead-models .tools-block { padding-top: 26px; border-top: 1px solid var(--line-soft); }


.model-list { list-style: none; margin: 14px 0 0; padding: 0; }
.tool-list { list-style: none; margin: 12px 0 0; padding: 0; }

.tool-list li {
  display: grid;
  grid-template-columns: 1fr 84px 108px;
  align-items: center;
  gap: 12px;
  padding: 7px 0;
}

.tl-name { font-family: var(--mono); font-size: 12.5px; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tl-bar { position: relative; height: 5px; background: var(--line-soft); }
.tl-bar i { position: absolute; inset: 0 auto 0 0; background: var(--data); opacity: 0.55; }
.tl-calls { font-family: var(--mono); font-size: 12.5px; color: var(--muted); text-align: right; }

.model-list li {
  display: grid;
  grid-template-columns: 1fr 84px 108px;
  align-items: center;
  gap: 12px;
  padding: 9px 0;
  border-bottom: 1px solid var(--line-soft);
}

.model-list li:last-child { border-bottom: 0; }

.ml-name {
  display: flex;
  min-width: 0;
  font-family: var(--mono);
  font-size: 12.5px;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
}

/* The provider is context; the leaf is the model. Truncation takes the prefix. */
.ml-prov { flex: 0 1 auto; min-width: 0; color: var(--dim); overflow: hidden; text-overflow: ellipsis; }
.ml-leaf { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }

.ml-bar { position: relative; height: 5px; background: var(--line-soft); }
.ml-bar i { position: absolute; inset: 0 auto 0 0; background: var(--data); }

.ml-pct {
  font-family: var(--mono);
  font-size: 12.5px;
  color: var(--muted);
  text-align: right;
}

.cache-block { margin-top: 40px; }

.card-projects { margin-top: 16px; }

.project-list { list-style: none; margin: 10px 0 0; padding: 0; }

.project-list li {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: baseline;
  gap: 16px;
  padding: 5px 0;
}

.pj-name { font-family: var(--mono); font-size: 12.5px; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pj-tokens { font-family: var(--mono); font-size: 12.5px; color: var(--muted); text-align: right; }

.cache-bar {
  margin-top: 12px;
  height: 6px;
  background: var(--line-soft);
  position: relative;
}

.cache-bar i { position: absolute; inset: 0 auto 0 0; background: var(--accent); }

.cache-note {
  margin-top: 9px;
  font-family: var(--mono);
  font-size: 12px;
  color: var(--dim);
}

.heatmap { padding-top: 14px; border-top: 1px solid var(--line-soft); }

.hm-grid {
  display: grid;
  grid-auto-flow: column;
  grid-template-rows: repeat(7, 1fr);
  grid-auto-columns: 1fr;
  gap: 2px;
  height: 96px;
  margin-top: 10px;
}

.hm-cell { background: var(--line-soft); min-width: 4px; }

.hm-months {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: 1fr;
  gap: 2px;
  margin-top: 5px;
  font-family: var(--mono);
  font-size: 9.5px;
  color: var(--dim);
  letter-spacing: 0.04em;
}
.hm-empty { background: transparent; }
.hm-zero { background: transparent; }
.hm-l1 { background: #cfe3d9; }
.hm-l2 { background: #a3ccbb; }
.hm-l3 { background: #5f9d84; }
.hm-l4 { background: #145c49; }

.facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(144px, 1fr));
  margin-bottom: 20px;
  background: var(--panel);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
  overflow: hidden;
}

.fact { padding: 16px 20px; border-right: 1px solid var(--line-soft); }
.fact:last-child { border-right: 0; }

.fact-num {
  white-space: nowrap;
  font-family: var(--mono);
  font-size: 23px;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}

.fact-label {
  margin-top: 3px;
  font-family: var(--mono);
  font-size: 10.5px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--dim);
}

.panels {
  display: grid;
  grid-template-columns: 1.3fr 1fr 1fr;
  gap: 20px;
  align-items: start;
}

.panel {
  padding: 18px 20px 14px;
  background: var(--panel);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
}

.panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 11px;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--line-soft);
}

.panel-head h3 {
  margin: 0;
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 400;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--muted);
}

.panel-note { font-family: var(--mono); font-size: 10.5px; color: var(--dim); }

.month-list, .rank-list { margin: 0; padding: 0; list-style: none; }

.month-row {
  display: grid;
  grid-template-columns: 66px 1fr 44px;
  align-items: center;
  gap: 12px;
  padding: 5px 0;
}

.month-label { font-family: var(--mono); font-size: 12px; color: var(--muted); }

.month-bar {
  height: 9px;
  background: var(--bg);
  border-radius: 2px;
  overflow: hidden;
}

.month-bar > span { display: block; height: 100%; background: var(--accent); opacity: 0.75; }

.month-val {
  font-family: var(--mono);
  font-size: 12px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.rank-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 14px;
  align-items: baseline;
  padding: 8px 0;
  border-bottom: 1px solid var(--line-soft);
}

.rank-row:last-child { border-bottom: 0; }
.rank-row.two { grid-template-columns: minmax(0, 1fr) auto; }

.rank-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12.5px; }
.rank-row.two .rank-name { white-space: normal; overflow-wrap: anywhere; }

.rank-val, .rank-share {
  font-family: var(--mono);
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.rank-share { color: var(--dim); text-align: right; }

.rank-sub { display: block; margin-top: 3px; font-size: 11px; color: var(--dim); }

.mono { font-family: var(--mono); }

@media (max-width: 900px) {
  .panels { grid-template-columns: 1fr; }
}

/* At exactly 1200 the card stays 1200x675 for screenshots; below that it must
   scale down rather than overflow, or the headline numbers are cut in half. */
@media (max-width: 760px) {
  .page { padding-left: 14px; padding-right: 14px; }
}

/* Below 900px the poster stops being a poster and the card reflows into a
   mobile layout instead of shrinking. This block is last on purpose. */
/* ----- poster sizing: pure CSS, no scripting -----
   The card is a container, and every size inside is a percentage of its width.
   It is no wider than the viewport and no taller than 675/1200 of the viewport
   height, so the whole card fits without JS. */
@media (min-width: 900px) {
  .card {
    container-type: inline-size;
    width: min(1200px, 100vw, 177.777vh);
    height: auto;
    aspect-ratio: 1200 / 675;
    padding: 4cqw 5cqw 3.333cqw;
    border-radius: 0.833cqw;
  }

  .card .card-head { gap: 2cqw; padding-bottom: 2cqw; }
  .card .brand { gap: 0.917cqw; font-size: 1.25cqw; }
  .card .brand-mark { width: 0.75cqw; height: 1.5cqw; }
  .card .range { font-size: 1.042cqw; }
  .card .kicker { font-size: 1.042cqw; }
  .card .kicker-unit { margin-left: 0.667cqw; }
  .card .lead { gap: 5.333cqw; padding-top: 3.333cqw; }
  .card .lead-figure { gap: 1cqw; }
  .card .lead-num { font-size: 8.667cqw; }
  .card .lead-unit { font-size: 1.583cqw; }
  .card .lead-note { font-size: 1.083cqw; margin-top: 1.333cqw; }
  .card .model-list li { grid-template-columns: 1fr 7cqw 9cqw; gap: 1cqw; padding: 0.75cqw 0; }
  .card .tool-list li { grid-template-columns: 1fr 7cqw 9cqw; gap: 1cqw; padding: 0.583cqw 0; }
  .card .tl-name, .card .tl-calls { font-size: 1.042cqw; }
  .card .tl-bar { height: 0.417cqw; }
  .card .lead-models .block + .block { padding-top: 2.833cqw; }
  .card .ml-name, .card .ml-pct { font-size: 1.042cqw; }
  .card .ml-bar { height: 0.417cqw; }
  .card .cache-block { margin-top: 3.333cqw; }
  .card .card-projects { margin-top: 1.5cqw; }
  .card .project-list { margin-top: 0.833cqw; }
  .card .project-list li { padding: 0.333cqw 0; }
  .card .pj-name, .card .pj-tokens { font-size: 1.042cqw; }
  .card .cache-bar { height: 0.5cqw; margin-top: 1cqw; }
  .card .cache-note { font-size: 1.083cqw; margin-top: 0.75cqw; }
  .card .hm-grid { height: 8cqw; gap: 0.167cqw; margin-top: 0.833cqw; }

  /* A fifth left-column element, so a card with projects still fits 675px. */
  .card.has-projects { padding-bottom: 2.5cqw; }
  .card.has-projects .lead { padding-top: 2.833cqw; }
  .card.has-projects .cache-block { margin-top: 2cqw; }
  .card.has-projects .hm-grid { height: 6.167cqw; }
  .card .hm-months { font-size: 0.792cqw; gap: 0.167cqw; margin-top: 0.417cqw; }
  .card .card-foot { font-size: 1cqw; }
}

@media (max-width: 899px) {
  .card {
    width: 100%;
    height: auto;
    min-height: 0;
    padding: 22px 18px 18px;
    overflow: visible;
    border-radius: 8px;
  }

  .card-head {
    flex-wrap: wrap;
    gap: 8px 16px;
    padding-bottom: 16px;
  }

  .range { white-space: normal; }

  .lead {
    grid-template-columns: 1fr;
    gap: 26px;
    padding: 22px 0 8px;
  }

  .lead-num { font-size: 68px; margin-top: 6px; }

  .lead-note { margin-top: 12px; font-size: 12px; line-height: 1.5; }

  .cache-block { margin-top: 40px; }

  .model-list li, .tool-list li, .project-list li { grid-template-columns: 1fr auto; gap: 10px; align-items: start; }
  .pj-name { white-space: normal; overflow-wrap: anywhere; }
  .ml-bar, .tl-bar { display: none; }
  .ml-pct, .tl-calls { white-space: nowrap; }
  /* Narrow: let a long id wrap rather than clip what identifies it. The vendor
     prefix is context, so drop it here and keep the leaf. */
  .ml-name, .tl-name { white-space: normal; overflow-wrap: anywhere; }
  .ml-prov { display: none; }
  .ml-name { font-size: 11.5px; }

  .split { flex: none; }

  .split-head {
    flex-wrap: wrap;
    gap: 4px 12px;
    margin-bottom: 10px;
  }

  .split-table { font-size: 12px; }
  .split-table th, .split-table td { padding: 6px 0; }
  .split-table th { font-size: 10px; }

  .split-table .num {
    padding-left: 8px;
    font-size: 11.5px;
    white-space: normal;
  }

  .swatch { margin-right: 7px; }

  .card-foot {
    flex-direction: column;
    gap: 4px;
    margin-top: 12px;
    padding-top: 12px;
  }
}
"""


# ---------------------------------------------------------------------------
# document
# ---------------------------------------------------------------------------


_CARD_SCRIPT = """
(() => {
  const download = document.getElementById('save-card');
  const copy = document.getElementById('copy-card');
  if (!download && !copy) return;

  async function snapshot() {
    // Rebuild the page as card-only inside a 1200x675 iframe, so the media
    // queries and container units resolve at poster size.
    const source = document.documentElement.cloneNode(true);
    source.querySelectorAll('script, .card-tools').forEach((node) => node.remove());
    source.querySelector('.rest')?.remove();
    source.querySelector('body')?.classList.add('card-only');
    const frame = document.createElement('iframe');
    frame.style.cssText = 'position:fixed;left:-2000px;top:0;width:1200px;height:675px;border:0';
    frame.srcdoc = '<!DOCTYPE html>' + source.outerHTML;
    document.body.appendChild(frame);
    try {
      await new Promise((resolve, reject) => {
        frame.onload = resolve;
        setTimeout(() => reject(new Error('timeout')), 8000);
      });
      const inner = frame.contentDocument;
      const card = inner.getElementById('card');
      if (!card) throw new Error('no card');
      const clone = card.cloneNode(true);
      clone.style.width = '1200px';
      clone.style.height = '675px';
      const wrap = inner.createElement('div');
      wrap.setAttribute('xmlns', 'http://www.w3.org/1999/xhtml');
      wrap.style.cssText = 'width:1200px;height:675px;background:#f8f6ef';
      wrap.appendChild(clone);
      const css = inner.querySelector('style').textContent;
      const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="675">'
        + '<foreignObject width="1200" height="675"><style>' + css + '</style>'
        + new XMLSerializer().serializeToString(wrap) + '</foreignObject></svg>';

      const image = new Image();
      image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = reject;
      });
      const canvas = document.createElement('canvas');
      canvas.width = 1200;
      canvas.height = 675;
      const context = canvas.getContext('2d');
      context.fillStyle = '#f8f6ef';
      context.fillRect(0, 0, 1200, 675);
      context.drawImage(image, 0, 0);
      return canvas;
    } finally {
      frame.remove();
    }
  }

  async function act(button, done, failure) {
    const label = button.textContent;
    button.disabled = true;
    try {
      await done(await snapshot());
    } catch (error) {
      button.textContent = failure;
    } finally {
      setTimeout(() => {
        button.textContent = label;
        button.disabled = false;
      }, 2500);
    }
  }

  download?.addEventListener('click', () => act(download, async (canvas) => {
    const year = document.querySelector('.brand-year')?.textContent || '';
    const link = document.createElement('a');
    link.download = 'opencode-wrapped' + (year ? '-' + year : '') + '.png';
    link.href = canvas.toDataURL('image/png');
    link.click();
    download.textContent = 'Saved';
  }, 'Screenshot the card instead'));

  copy?.addEventListener('click', () => act(copy, async (canvas) => {
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
    copy.textContent = 'Copied';
  }, 'Clipboard blocked'));
})();
"""

def render(doc: dict, projects: bool = False, card_only: bool = False) -> str:
    """Render the wrapped.json document as one complete HTML page.

    `card_only` drops everything below the card and the page padding, so a
    1200x675 screenshot is exactly the card with no crop.
    """
    doc = _dict(doc)
    body_class = ' class="card-only"' if card_only else ""
    rest = "" if card_only else f"{_rest(doc)}\n"
    tools = "" if card_only else (
        '<div class="card-tools">'
        '<span>1200&times;675</span>'
        '<button id="copy-card" type="button">Copy PNG</button>'
        '<button id="save-card" type="button">Download PNG</button>'
        "</div>"
    )
    script = "" if card_only else f"<script>{_CARD_SCRIPT}</script>\n"
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light">\n'
        "<title>opencode wrapped</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        f"<body{body_class}>\n"
        '<main class="page">\n'
        f"{tools}"
        f'<div class="card-scroll">{card(doc, projects)}</div>\n'
        f"{rest}"
        "</main>\n"
        f"{script}"
         + "</body>\n"
        "</html>\n"
    )


def card_png(doc: dict, out_path, browser: str, projects: bool = False,
             width: int = 1200, height: int = 675) -> None:
    """Render the card-only page and screenshot it at exactly 1200x675."""
    import subprocess
    import tempfile
    from pathlib import Path

    page_html = render(doc, projects=projects, card_only=True)
    with tempfile.TemporaryDirectory(prefix="opencode-wrapped-") as td:
        page = Path(td) / "card.html"
        page.write_text(page_html, encoding="utf-8")
        profile = Path(td) / "profile"
        result = subprocess.run(
            [
                browser,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--hide-scrollbars",
                "--force-device-scale-factor=1",
                f"--window-size={width},{height}",
                "--virtual-time-budget=3000",
                f"--user-data-dir={profile}",
                f"--screenshot={out_path}",
                page.as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    if result.returncode != 0 or not Path(out_path).exists():
        raise RuntimeError("the browser did not produce a PNG")


def main() -> int:
    try:
        doc = json.load(sys.stdin)
    except json.JSONDecodeError:
        print("error: stdin is not valid JSON; expected a wrapped.json document", file=sys.stderr)
        return 1
    if not isinstance(doc, dict):
        print("error: expected a JSON object on stdin", file=sys.stderr)
        return 2
    sys.stdout.write(render(doc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
