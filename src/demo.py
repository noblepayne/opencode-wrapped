#!/usr/bin/env python3
"""Plausible fake data, so the artifact can be shown without anyone's history.

Purpose: a co-host or a show viewer can see the shape before running it on their
own store, and the show can put the card on screen without exposing real project
paths. Numbers are invented but internally consistent (shares sum to 1).
"""

from __future__ import annotations

PROFILE = {
    "schema": 1,
    "generated_at": "2026-12-05T20:00:00Z",
    "share_safe": True,
    "scope": {"mode": "year", "year": 2026},
    "range": {"start": "2026-01-06", "end": "2026-12-05", "days": 334},
    "totals": {
        "sessions": 1284,
        "active_days": 197,
        "streak_days": 38,
        "models": 47,
        "tokens": 9_811_000_000,
        "input": 620_000_000,
        "output": 21_000_000,
        "reasoning": 14_000_000,
        "cache_read": 9_150_000_000,
        "cache_write": 6_000_000,
        "cache_share": 0.933,
        "tool_calls": 8510,
        "compactions": 96,
        "sessions_compacted": 51,
        "notional_cost": 74.18,
    },
    "by_source": [
        {"key": "allowance", "label": "Go allowance", "tokens": 5_190_000_000, "share": 0.529, "notional_cost": 41.00},
        {"key": "free", "label": "Free", "tokens": 2_600_000_000, "share": 0.265, "notional_cost": 12.40},
        {"key": "paid", "label": "Paid", "tokens": 1_700_000_000, "share": 0.173, "notional_cost": 18.30},
        {"key": "local", "label": "Local", "tokens": 320_000_000, "share": 0.033, "notional_cost": 2.48},
        {"key": "unknown", "label": "Unknown", "tokens": 1_000_000, "share": 0.000, "notional_cost": 0.0},
    ],
    "top_models": [
        {"model": "workhorse", "tokens": 3_400_000_000, "share": 0.346},
        {"model": "workhorse-zdr-free", "tokens": 1_900_000_000, "share": 0.193},
        {"model": "hy4-flash", "tokens": 1_100_000_000, "share": 0.112},
        {"model": "deepseek-v4.1-flash", "tokens": 900_000_000, "share": 0.092},
        {"model": "free-mech", "tokens": 610_000_000, "share": 0.062},
    ],
    "top_projects": [
        {"label": "lattice", "tokens": 1_800_000_000},
        {"label": "nixos-config", "tokens": 1_200_000_000},
        {"label": "podcast-tools", "tokens": 940_000_000},
        {"label": "resume", "tokens": 610_000_000},
        {"label": "grocery-list", "tokens": 480_000_000},
    ],
    "months": [
        {"month": "2026-01", "sessions": 41},
        {"month": "2026-02", "sessions": 63},
        {"month": "2026-03", "sessions": 88},
        {"month": "2026-04", "sessions": 104},
        {"month": "2026-05", "sessions": 97},
        {"month": "2026-06", "sessions": 121},
        {"month": "2026-07", "sessions": 143},
        {"month": "2026-08", "sessions": 118},
        {"month": "2026-09", "sessions": 129},
        {"month": "2026-10", "sessions": 151},
        {"month": "2026-11", "sessions": 163},
        {"month": "2026-12", "sessions": 66},
    ],
    "tools": [
        {"name": "bash", "calls": 4210},
        {"name": "read", "calls": 2380},
        {"name": "edit", "calls": 910},
        {"name": "grep", "calls": 480},
        {"name": "write", "calls": 320},
        {"name": "websearch", "calls": 210},
    ],
    "busiest_day": {"date": "2026-11-14", "sessions": 39},
    "peak_hour": 15,
}


def build(share_safe: bool = True, strict: bool = False, masks=None) -> dict:
    import copy
    import fnmatch

    doc = copy.deepcopy(PROFILE)
    doc["share_safe"] = share_safe
    if share_safe:
        doc["redacted"] = True

    patterns = [m.lower() for m in (masks or []) if m.strip()]
    for i, project in enumerate(doc.get("top_projects") or [], start=1):
        label = str(project.get("label") or "")
        if share_safe:
            project["label"] = f"project-{i}"
        elif patterns and any(fnmatch.fnmatchcase(label.lower(), pat) for pat in patterns):
            project["label"] = f"private-project-{i}"
    if share_safe and strict:
        for i, tool in enumerate(doc.get("tools") or [], start=1):
            tool["name"] = f"custom-tool-{i}"
        for model in doc.get("top_models") or []:
            model.pop("providers", None)
    # A deterministic active-day pattern, so --demo shows the heatmap too.
    pattern = [2, 3, 1, 4, 2, 0, 3, 5, 2, 1, 4, 3]
    days = []
    for month in range(1, 13):
        for day in range(1, 29, 3):
            sessions = pattern[(month + day) % len(pattern)]
            if sessions:
                days.append({"date": f"2026-{month:02d}-{day:02d}", "sessions": sessions})
    doc["days"] = days
    return doc
