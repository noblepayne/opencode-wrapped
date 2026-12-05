#!/usr/bin/env python3
"""Terminal one-pager for wrapped.json.

Reads the document described in contract.json and prints a fixed-width summary.
Standard library only. ASCII only, so it pastes cleanly into chat or a show doc.
"""

import argparse
import json
import math
import sys

LABEL_W = 40
NUM_W = 10
PCT_W = 9
COST_W = 12
BAR_W = 36
MAX_MODELS = 10
MAX_PROJECTS = 8


# ---------------------------------------------------------------- formatting

def _trim(value, places):
    """Fixed decimals, then drop trailing zeros: 36.07, 2.26, 934, 93.4."""
    text = ("%." + str(places) + "f") % value
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _number(value):
    """Return a float, or None when the value is not a usable number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def fmt_count(value):
    """Token-style magnitude: 36.07B, 2.26B, 934M, 990M, 12.1K."""
    number = _number(value)
    if number is None:
        return "-"
    sign = "-" if number < 0 else ""
    number = abs(number)
    if number >= 999.995e9:
        return sign + _trim(number / 1e12, 2) + "T"
    if number >= 999.995e6:
        return sign + _trim(number / 1e9, 2) + "B"
    if number >= 999.95e3:
        return sign + _trim(number / 1e6, 1) + "M"
    if number >= 1e3:
        return sign + _trim(number / 1e3, 1) + "K"
    return sign + str(int(round(number)))


def fmt_int(value):
    """Ordinary counts: 3,520 sessions, 102 models, 62 starts."""
    number = _number(value)
    if number is None:
        return "-"
    return f"{int(round(number)):,}"


def fmt_pct(value):
    """Fraction to percent: 0.934 -> 93.4%."""
    number = _number(value)
    if number is None:
        return "-"
    percent = number * 100.0
    if percent == 0:
        return "0%"
    if 0 < percent < 0.1:
        return "<0.1%"
    if abs(percent - 100.0) < 0.05:
        return "100%"
    return "%.1f%%" % percent


def fmt_money(value):
    """Notional cost, always two places."""
    number = _number(value)
    if number is None:
        return "-"
    return f"${number:,.2f}"


def fit(text, width):
    """Truncate a label to a fixed column without breaking the grid."""
    text = str(text)
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


# ------------------------------------------------------------------- layout

def _line(label, values, widths, label_w=LABEL_W):
    cells = [fit(label, label_w).ljust(label_w)]
    for value, width in zip(values, widths, strict=True):
        cells.append(str(value).rjust(width))
    return "  " + "".join(cells)


def _metric(label, value, note=""):
    line = label.ljust(17) + " " + value
    if note:
        line += "   " + note
    return line


def _date_span(rng):
    start = rng.get("start")
    end = rng.get("end")
    if not start and not end:
        return ""
    span = "%s -> %s" % (start or "?", end or "?")
    if rng.get("days") is not None:
        span += " (%s days)" % fmt_int(rng.get("days"))
    return span


def _meta_line(totals):
    bits = []
    if totals.get("sessions") is not None:
        bits.append(fmt_int(totals.get("sessions")) + " sessions")
    if totals.get("active_days") is not None:
        bits.append(fmt_int(totals.get("active_days")) + " active days")
    if totals.get("streak_days") is not None:
        bits.append(fmt_int(totals.get("streak_days")) + "-day streak")
    if totals.get("compactions") is not None:
        bits.append(fmt_int(totals.get("compactions")) + " compactions")
    return "   ".join(bits)


def _source_rows(sources, totals):
    rows = [
        _line("SOURCE", ["TOKENS", "SHARE", "NOTIONAL"], [NUM_W, PCT_W, COST_W]),
    ]
    if not sources:
        rows.append("  (no source data)")
        return rows

    for source in sources:
        label = source.get("label") or source.get("key") or "?"
        rows.append(
            _line(
                label,
                [
                    fmt_count(source.get("tokens")),
                    fmt_pct(source.get("share")),
                    fmt_money(source.get("notional_cost")),
                ],
                [NUM_W, PCT_W, COST_W],
            )
        )

    rows.append(_line("", ["-" * 6, "-" * 5, "-" * 8], [NUM_W, PCT_W, COST_W]))
    total_share = fmt_pct(1.0) if _number(totals.get("tokens")) else "-"
    rows.append(
        _line(
            "total",
            [
                fmt_count(totals.get("tokens")),
                total_share,
                fmt_money(totals.get("notional_cost")),
            ],
            [NUM_W, PCT_W, COST_W],
        )
    )
    if _number(totals.get("notional_cost")) is not None:
        rows.append("  notional cost is an accounting figure, not cash spent.")
    return rows


def _tool_rows(tools):
    rows = [_line("TOOLS", ["CALLS"], [NUM_W])]
    if not tools:
        rows.append("  (no tool data)")
        return rows
    for tool in tools[:10]:
        rows.append(_line(tool.get("name") or "?", [fmt_int(tool.get("calls"))], [NUM_W]))
    return rows


def _model_rows(models):
    rows = [
        _line("TOP MODELS", ["TOKENS", "SHARE"], [NUM_W, PCT_W]),
    ]
    if not models:
        rows.append("  (none)")
        return rows

    for model in models[:MAX_MODELS]:
        rows.append(
            _line(
                model.get("model") or "?",
                [fmt_count(model.get("tokens")), fmt_pct(model.get("share"))],
                [NUM_W, PCT_W],
            )
        )
    if len(models) > MAX_MODELS:
        rows.append("  (+%d more)" % (len(models) - MAX_MODELS))
    return rows


def _project_rows(projects):
    rows = [
        _line("TOP PROJECTS", ["TOKENS"], [NUM_W]),
    ]
    if not projects:
        rows.append("  (none)")
        return rows

    for project in projects[:MAX_PROJECTS]:
        rows.append(
            _line(
                project.get("label") or "?",
                [fmt_count(project.get("tokens"))],
                [NUM_W],
            )
        )
    if len(projects) > MAX_PROJECTS:
        rows.append("  (+%d more)" % (len(projects) - MAX_PROJECTS))
    return rows


def _month_rows(months):
    rows = [
        _line("MONTHS", ["SESSIONS"], [NUM_W], label_w=12),
    ]
    if not months:
        rows.append("  (none)")
        return rows

    peak = 0
    for month in months:
        sessions = _number(month.get("sessions"))
        if sessions is not None and sessions > peak:
            peak = sessions

    for month in months:
        sessions = _number(month.get("sessions"))
        if sessions is None:
            rows.append(_line(month.get("month") or "?", ["-"], [NUM_W], label_w=12))
            continue
        count = int(round(sessions))
        bar = ""
        if peak > 0 and count > 0:
            bar = "  " + "#" * max(1, int(round(BAR_W * count / peak)))
        rows.append(
            _line(month.get("month") or "?", [fmt_int(count)], [NUM_W], label_w=12) + bar
        )
    return rows


def _footer(doc):
    bits = []
    busiest = doc.get("busiest_day")
    if not isinstance(busiest, dict):
        busiest = {}
    if busiest.get("date"):
        bits.append(
            "busiest day %s (%s sessions)"
            % (busiest.get("date"), fmt_int(busiest.get("sessions")))
        )
    hour = doc.get("peak_hour")
    if isinstance(hour, int) and not isinstance(hour, bool) and 0 <= hour <= 23:
        bits.append("peak hour %02d:00 local" % hour)
    return "   ".join(bits)


# ------------------------------------------------------------------ renderer

def render(doc: dict) -> str:
    if not isinstance(doc, dict):
        doc = {}
    totals = doc.get("totals")
    if not isinstance(totals, dict):
        totals = {}
    rng = doc.get("range")
    if not isinstance(rng, dict):
        rng = {}
    out = []

    title = "opencode wrapped"
    scope = doc.get("scope") if isinstance(doc.get("scope"), dict) else {}
    if scope.get("mode") == "all":
        title += "   all time"
        span = _date_span(rng)
        if span:
            title += "   " + span
    elif scope.get("year") is not None:
        title += "   " + str(scope.get("year"))
    sessions = totals.get("sessions")
    days = rng.get("days")
    if scope.get("mode") != "all":
        if sessions:
            if isinstance(days, int) and days > 0:
                title += "   %s days" % days
        else:
            title += "   no sessions"
    if doc.get("share_safe"):
        title += "   [share-safe]"
    out.append(title)

    out.append("")
    out.append(_metric("distinct models", fmt_int(totals.get("models"))))
    out.append(_metric("total tokens", fmt_count(totals.get("tokens"))))

    cache_note = ""
    if totals.get("cache_read") is not None and totals.get("tokens") is not None:
        cache_note = "(%s of %s)" % (
            fmt_count(totals.get("cache_read")),
            fmt_count(totals.get("tokens")),
        )
    out.append(_metric("cache share", fmt_pct(totals.get("cache_share")), cache_note))

    out.append("")
    out.extend(_model_rows(doc.get("top_models") or []))

    if doc.get("tools"):
        out.append("")
        out.extend(_tool_rows(doc.get("tools") or []))

    if doc.get("by_source"):
        out.append("")
        out.extend(_source_rows(doc.get("by_source") or [], totals))

    out.append("")
    out.extend(_project_rows(doc.get("top_projects") or []))

    out.append("")
    out.extend(_month_rows(doc.get("months") or []))

    footer_lines = []
    footer = _footer(doc)
    if footer:
        footer_lines.append(footer)
    meta = _meta_line(totals)
    if meta:
        footer_lines.append(meta)
    if footer_lines:
        out.append("")
        out.extend(footer_lines)

    return "\n".join(out)


# ----------------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Render wrapped.json as a fixed-width terminal one-pager."
    )
    parser.parse_args(argv)

    try:
        doc = json.load(sys.stdin)
    except json.JSONDecodeError:
        print("error: stdin is not valid JSON; expected a wrapped.json document", file=sys.stderr)
        return 2

    if not isinstance(doc, dict):
        print("error: expected a JSON object on stdin", file=sys.stderr)
        return 2


    print(render(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
