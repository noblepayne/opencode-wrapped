#!/usr/bin/env python3
"""Contract test for the query layer.

Asserts exact numbers against a fixed fixture, so a change in the SQL or the
aggregation is caught rather than silently redefined. Golden contract: if these
numbers move, investigate; do not update them to match the code.

    python3 tests/test_stats.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract  # noqa: E402
import fixture  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def run(db: Path, share: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ, OPENCODE_DB=str(db), OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
    cmd = [sys.executable, str(ROOT / "wrapped.py"), "stats"] + (["--share"] if share else [])
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)


def doc(db: Path, share: bool = False, extra: list[str] | None = None) -> dict:
    env = dict(os.environ, OPENCODE_DB=str(db), OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
    cmd = [sys.executable, str(ROOT / "wrapped.py"), "stats"] + (["--share"] if share else []) + (extra or [])
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, f"stats exited {res.returncode}: {res.stderr[:400]}"
    return json.loads(res.stdout)




def tiny_db(path: Path, rows) -> Path:
    """rows: (id, model, provider, cost, input) at one 2026 timestamp."""
    import sqlite3
    from datetime import datetime
    con = sqlite3.connect(path)
    con.execute("""create table session_v2(id text, directory text, model text, cost real,
        tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
        tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
    ts = int(datetime.fromisoformat("2026-06-01 10:00").timestamp() * 1000)
    for sid, model, provider, cost, ti in rows:
        con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, f"/home/somebody/{sid}", json.dumps({"id": model, "providerID": provider}),
                     cost, ti, 100, 0, 500, 0, ts, ts, "build", "t"))
    con.commit()
    con.close()
    return path

def main() -> int:
    ok = True

    def check(label, condition, detail=""):
        nonlocal ok
        if not condition:
            print(f"FAIL: {label}" + (f": {detail}" if detail else ""))
            ok = False

    with tempfile.TemporaryDirectory() as td:
        db = fixture.build(Path(td))
        d = doc(db)
        t = d["totals"]

        # The contract is data; the test interprets it rather than restating it.
        problems = contract.validate(d)
        check("matches contract.json", not problems, "; ".join(problems[:4]))
        check("schema version", d["schema"] == contract.load()["version"])

        for field, want in fixture.EXPECTED.items():
            if field in ("range_days", "busiest_day", "busiest_sessions", "peak_hour"):
                continue
            check(f"totals.{field}", t[field] == want, f"{t[field]} != {want}")

        # The headline percentage must be observed, not just the totals: the fixture
        # has a non-zero cache write, so a denominator that ignores it gives 13000/18350.
        check("cache_share", t["cache_share"] == fixture.EXPECTED_CACHE_SHARE,
              f"{t['cache_share']} != {fixture.EXPECTED_CACHE_SHARE}")

        check("range days", d["range"]["days"] == fixture.EXPECTED["range_days"], str(d["range"]))
        check("busiest day", d["busiest_day"]["date"] == fixture.EXPECTED["busiest_day"], str(d["busiest_day"]))
        check("busiest sessions", d["busiest_day"]["sessions"] == fixture.EXPECTED["busiest_sessions"])
        check("peak hour", d["peak_hour"] == fixture.EXPECTED["peak_hour"], str(d["peak_hour"]))

        tools = [(x["name"], x["calls"]) for x in d["tools"]]
        check("tools counted in scope", tools == fixture.EXPECTED_TOOLS, str(tools))

        priced = doc(db, extra=["--cost"])
        buckets = {s["key"]: s["tokens"] for s in priced.get("by_source") or []}
        for key, want in fixture.EXPECTED_BUCKETS.items():
            check(f"bucket {key}", buckets.get(key) == want, f"{buckets.get(key)} != {want}")
        check("buckets sum to total", sum(buckets.values()) == t["tokens"], str(buckets))
        check("nothing asserted local", buckets.get("local") == 0, str(buckets))
        check("malformed metadata is unknown", buckets.get("unknown") == 300, str(buckets))

        # Scope: the default is one calendar year, --all is the whole store, and a
        # year with nothing in it is empty rather than everything.
        check("default scope is a year", d["scope"]["mode"] == "year", str(d.get("scope")))
        check("default year excludes the out-of-year session", t["sessions"] == 5, str(t["sessions"]))

        every = doc(db, extra=["--all"])
        check("--all scope mode", every["scope"]["mode"] == "all", str(every.get("scope")))
        every_tools = [(x["name"], x["calls"]) for x in every["tools"]]
        check("--all includes out-of-year tool calls", every_tools == fixture.ALL_TIME_TOOLS, str(every_tools))
        check("cost split absent by default", "by_source" not in d, "by_source leaked without --cost")
        check("--cost includes the split", bool(priced.get("by_source")), "no by_source with --cost")
        check("--cost matches contract", not contract.validate(priced), "; ".join(contract.validate(priced)[:3]))
        check("--all matches contract", not contract.validate(every), "; ".join(contract.validate(every)[:3]))
        for field, want in fixture.ALL_TIME.items():
            check(f"--all {field}", every["totals"][field] == want, f"{every['totals'][field]} != {want}")

        old = doc(db, extra=["--year", "2025"])
        check("--year matches contract", not contract.validate(old), "; ".join(contract.validate(old)[:3]))
        check("--year 2025 scopes to that year", old["scope"] == {"mode": "year", "year": 2025}, str(old.get("scope")))
        check("--year 2025 sessions", old["totals"]["sessions"] == 1, str(old["totals"]["sessions"]))
        check("--year 2025 tokens", old["totals"]["tokens"] == 2000, str(old["totals"]["tokens"]))

        empty = doc(db, extra=["--year", "2024"])
        check("empty year is empty", empty["totals"]["sessions"] == 0, str(empty["totals"]["sessions"]))
        check("empty year still validates", not contract.validate(empty), "; ".join(contract.validate(empty)[:3]))
        # Absence, not sentinels: an empty scope must not invent a range, a busiest
        # day or a peak hour, and the document must contain no nulls at all.
        for key in ("range", "busiest_day", "peak_hour"):
            check(f"empty year omits {key}", key not in empty, str(empty.get(key)))
        check("empty year has no nulls", "null" not in json.dumps(empty), "a null appeared")
        nonempty = doc(db)
        for key in ("range", "busiest_day", "peak_hour"):
            check(f"populated report has {key}", key in nonempty, str(nonempty.get(key)))
        check("populated report has no nulls", "null" not in json.dumps(nonempty), "a null appeared")

        # demo carries its own dataset; scope flags are refused rather than ignored
        env_demo = dict(os.environ, OPENCODE_DB=str(db))
        demo_res = subprocess.run(
            [sys.executable, str(ROOT / "wrapped.py"), "stats", "--demo", "--all"],
            env=env_demo, capture_output=True, text=True, timeout=60,
        )
        check("demo+scope refuses", demo_res.returncode == 2, str(demo_res.returncode))
        check("demo+scope explains", "--demo" in demo_res.stderr, demo_res.stderr[:120])

        # Alias dereferencing: the store records whatever name was used, so an
        # alias must resolve to its model, or the model count is inflated by
        # local naming and the tokens split across two rows for one model.
        alias_db = Path(td) / "alias.db"
        import sqlite3
        con = sqlite3.connect(alias_db)
        con.execute("""create table session_v2(id text, directory text, model text, cost real,
            tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
            tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
        for sid, mid in (("a", "workhorse"), ("b", "deepseek-x")):
            con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sid, "/p", json.dumps({"id": mid, "providerID": "opencode-go"}),
                         0.5, 1000, 100, 0, 0, 0, fixture._epoch("2026-05-01 10:00"),
                         fixture._epoch("2026-05-01 10:00"), "build", "t"))
        con.commit()
        con.close()
        cfg = Path(td) / "oc.json"
        cfg.write_text(json.dumps({"providers": {"opencode-go": {"models": {
            "workhorse": {"modelID": "deepseek-x"}}}}}))
        raw = doc(alias_db, extra=["--config", str(cfg)])
        check("alias merged into one model", raw["totals"]["models"] == 1, str(raw["totals"]["models"]))
        check("alias tokens merged", raw["totals"]["tokens"] == 2200, str(raw["totals"]["tokens"]))
        labels = [m["model"] for m in raw["top_models"]]
        check("alias dereferenced", labels == ["deepseek-x"], str(labels))
        underef = doc(alias_db, extra=["--config", str(Path(td) / "nope.json")])
        check("without config the alias stays", underef["totals"]["models"] == 2, str(underef["totals"]["models"]))

        # Contract validation in the modes that change the document's shape,
        # not just the default. A wrong type in one mode used to pass.
        modes = [
            ("default", []),
            ("share", ["--share"]),
            ("strict", ["--share", "--strict"]),
            ("mask", ["--mask", "secret-*"]),
            ("cost", ["--cost"]),
            ("all", ["--all"]),
            ("year", ["--year", "2025"]),
        ]
        for name, flags in modes:
            problems = contract.validate(doc(db, extra=flags))
            check(f"contract holds: {name}", not problems, str(problems[:3]))

        # A Windows store must reduce to a basename, and masking must see it.
        import sqlite3
        from datetime import datetime
        win = Path(td) / "windows.db"
        con = sqlite3.connect(win)
        con.execute("""create table session_v2(id text, directory text, model text, cost real,
            tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
            tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
        ts = int(datetime.fromisoformat("2026-06-01 10:00").timestamp() * 1000)
        con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("w", "C:\\Users\\alice\\secret-repo",
                     json.dumps({"id": "m", "providerID": "openai"}), 0.0,
                     1000, 100, 0, 500, 0, ts, ts, "build", "t"))
        con.commit()
        con.close()
        win_raw = doc(win)
        check("windows path reduced to basename",
              [x["label"] for x in win_raw["top_projects"]] == ["secret-repo"],
              str(win_raw["top_projects"]))
        win_mask = doc(win, extra=["--mask", "secret-*"])
        check("windows path is maskable",
              [x["label"] for x in win_mask["top_projects"]] == ["private-project-1"],
              str(win_mask["top_projects"]))
        win_share = doc(win, share=True)
        check("windows path redacted under --share", "alice" not in json.dumps(win_share),
              str(win_share["top_projects"]))

        # The demo must satisfy the same contract and the same privacy flags it
        # demonstrates, or it teaches a shape the tool does not emit.
        demo_variants = [
            ("demo", ["--demo"]),
            ("demo share", ["--demo", "--share"]),
            ("demo strict", ["--demo", "--share", "--strict"]),
        ]
        for name, flags in demo_variants:
            problems = contract.validate(doc(db, extra=flags))
            check(f"contract holds: {name}", not problems, str(problems[:3]))
        demo_share = doc(db, extra=["--demo", "--share"])
        check("demo share relabels projects",
              all(x["label"].startswith("project-") for x in demo_share["top_projects"]),
              str(demo_share["top_projects"][:2]))
        demo_strict = doc(db, extra=["--demo", "--share", "--strict"])
        check("demo strict masks tools",
              all(t["name"].startswith("custom-tool-") for t in demo_strict["tools"]),
              str(demo_strict["tools"][:2]))
        demo_mask = doc(db, extra=["--demo", "--mask", "lattice"])
        labels = [x["label"] for x in demo_mask["top_projects"]]
        check("demo mask applies", "lattice" not in labels and "private-project-1" in labels,
              str(labels))

        # Cost edges the fixture leaves at zero: a paid provider with a cost,
        # and a local endpoint that also recorded one. Local wins.
        edge = tiny_db(Path(td) / "edges.db", [
            ("paid", "gpt-6", "openai", 1.25, 1000),
            ("local", "llama", "ollama", 1.25, 1000),
        ])
        edge_doc = doc(edge, extra=["--cost"])
        buckets = {b["key"]: b for b in edge_doc["by_source"]}
        check("paid provider is paid", buckets["paid"]["tokens"] == 1600, str(buckets))
        check("paid cost is recorded", buckets["paid"]["notional_cost"] == 1.25, str(buckets))
        check("local wins over cost", buckets["local"]["tokens"] == 1600, str(buckets))
        check("local cost is recorded", buckets["local"]["notional_cost"] == 1.25, str(buckets))
        check("model share sums to one",
              abs(sum(m["share"] for m in edge_doc["top_models"]) - 1.0) < 1e-9,
              str([m["share"] for m in edge_doc["top_models"]]))
        check("source share sums to one",
              abs(sum(b["share"] for b in edge_doc["by_source"]) - 1.0) < 1e-9,
              str([b["share"] for b in edge_doc["by_source"]]))

        # Alias lookup is per provider: the same alias on two providers must
        # resolve to two models, not one merged label.
        alias2 = tiny_db(Path(td) / "alias2.db", [
            ("a", "x", "provider-a", 0.0, 1000),
            ("b", "x", "provider-b", 0.0, 1000),
        ])
        cfg2 = Path(td) / "alias2.json"
        cfg2.write_text(json.dumps({"providers": {
            "provider-a": {"models": {"x": {"modelID": "model-a"}}},
            "provider-b": {"models": {"x": {"modelID": "model-b"}}},
        }}))
        alias2_doc = doc(alias2, extra=["--config", str(cfg2)])
        labels = sorted(m["model"] for m in alias2_doc["top_models"])
        check("alias is provider scoped", labels == ["model-a", "model-b"], str(labels))

        # Refusal: a missing database must fail, not report an empty year, and must
        # not print a traceback or an absolute path.
        missing = Path(td) / "nope.db"
        env = dict(os.environ, OPENCODE_DB=str(missing))
        res = subprocess.run([sys.executable, str(ROOT / "wrapped.py"), "stats"],
                             env=env, capture_output=True, text=True, timeout=60)
        check("missing db exits non-zero", res.returncode != 0)
        check("missing db prints one error line", res.stderr.count("\n") <= 1, repr(res.stderr[:200]))
        check("missing db has no traceback", "Traceback" not in res.stderr, res.stderr[:200])
        check("missing db redacts paths", str(missing.parent) not in res.stderr, res.stderr[:200])

    print("stats contract OK" if ok else "stats contract FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
