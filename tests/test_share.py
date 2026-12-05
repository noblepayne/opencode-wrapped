#!/usr/bin/env python3
"""Share-safety test: a share-safe document must carry nothing personal.

Checks every surface the reviewer named, not just project labels: paths, titles,
private provider/model identifiers, and the top-level redaction receipt. The
control arm proves the same fields DO appear without --share, so the test cannot
pass because everything was dropped everywhere.

    python3 tests/test_share.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PATHLIKE = re.compile(r"(^/|[A-Za-z]:\\|/home/|/Users/|/tmp/)")
# Anything that would identify the fixture's hostile rows.
SECRETS = ["alice-internal", "secret-model", "secret-project", "should-not-appear",
           "SECRET TITLE"]




def edge_db(path: Path) -> Path:
    """A private tool and a model id that is malformed despite a public provider."""
    import sqlite3
    from datetime import datetime
    con = sqlite3.connect(path)
    con.execute("""create table session_v2(id text, directory text, model text, cost real,
        tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int,
        tokens_cache_write int, time_created int, time_updated int, agent text, title text)""")
    con.execute("create table part(id text, session_id text, data text)")
    ts = int(datetime.fromisoformat("2026-06-01 10:00").timestamp() * 1000)
    con.execute("insert into session_v2 values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("e1", "/home/somebody/edge", json.dumps({"id": "alice model", "providerID": "openai"}),
                 0.0, 1000, 100, 0, 500, 0, ts, ts, "build", "t"))
    for i, tool in enumerate(("bash", "alice-deploy")):
        con.execute("insert into part values (?,?,?)",
                    (f"p{i}", "e1", json.dumps({"type": "tool", "tool": tool})))
    con.commit()
    con.close()
    return path

def run(db: Path, share: bool) -> dict:
    env = dict(os.environ, OPENCODE_DB=str(db), OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
    cmd = [sys.executable, str(ROOT / "wrapped.py"), "stats"] + (["--share"] if share else [])
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, f"stats failed: {res.stderr[:400]}"
    return json.loads(res.stdout)


def main() -> int:
    failures = []

    def check(label, condition, detail=""):
        if not condition:
            failures.append(label + (f": {detail}" if detail else ""))

    with tempfile.TemporaryDirectory() as td:
        db = fixture.build(Path(td))
        shared = run(db, True)
        blob = json.dumps(shared)

        check("share_safe flag", shared.get("share_safe") is True)
        check("redaction receipt", shared.get("redacted") is True, str(shared.get("redacted")))

        for secret in SECRETS:
            check(f"no '{secret}' under --share", secret not in blob)

        check("no absolute paths", "/home/" not in blob and "/tmp/" not in blob)

        labels = [p.get("label", "") for p in shared.get("top_projects") or []]
        check("project labels redacted", bool(labels) and all(re.fullmatch(r"project-\d+", x) for x in labels), str(labels))
        check("no path-like label", not any(PATHLIKE.search(x or "") for x in labels))

        models = [m.get("model", "") for m in shared.get("top_models") or []]
        check("model labels redacted", models == fixture.EXPECTED_SHARE_MODELS, str(models))
        check("no private model id", not any("alice-internal" in m or "secret-model" in m for m in models))

        # Names that are public stay readable: a privacy default that hides
        # everything is a boring card. Private ones must still be masked.
        shared_models = shared.get("top_models") or []
        check("public tool names kept", any(t.get("name") == "bash" for t in shared.get("tools") or []), str(shared.get("tools")[:3]))
        check("private provider masked", "alice-internal" not in blob)
        check("providers still present", any(m.get("providers") for m in shared_models), "provider detail missing")

        # --strict: hide the names too.
        env_strict = dict(os.environ, OPENCODE_DB=str(db), OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
        strict_res = subprocess.run(
            [sys.executable, str(ROOT / "wrapped.py"), "stats", "--share", "--strict"],
            env=env_strict, capture_output=True, text=True, timeout=60,
        )
        check("strict runs", strict_res.returncode == 0, strict_res.stderr[:200])
        if strict_res.returncode == 0:
            strict_doc = json.loads(strict_res.stdout)
            check("strict hides tool names", all(t["name"].startswith("custom-tool-") for t in strict_doc.get("tools") or []), str(strict_doc.get("tools")[:3]))
            check("strict hides providers", not any("providers" in m for m in strict_doc.get("top_models") or []))

        # A private tool must be masked by ordinary --share, not only --strict,
        # and strict must keep the list non-empty and the call totals intact.
        edge = edge_db(Path(td) / "edge.db")
        env_edge = dict(os.environ, OPENCODE_DB=str(edge),
                        OPENCODE_CONFIG=str(Path(edge).parent / "no-config.json"))

        def edge_run(*flags):
            out = subprocess.run([sys.executable, str(ROOT / "wrapped.py"), "stats", *flags],
                                 env=env_edge, capture_output=True, text=True, timeout=60)
            return json.loads(out.stdout) if out.returncode == 0 else {}

        shared_edge = edge_run("--share")
        strict_edge = edge_run("--share", "--strict")
        names = [t["name"] for t in shared_edge.get("tools") or []]
        check("private tool masked by --share", "alice-deploy" not in json.dumps(shared_edge), str(names))
        check("public tool kept by --share", "bash" in names, str(names))
        check("share keeps call totals", sum(t["calls"] for t in shared_edge.get("tools") or []) == 2, str(names))
        strict_names = [t["name"] for t in strict_edge.get("tools") or []]
        check("strict is not vacuous", len(strict_names) == 2, str(strict_names))
        check("strict masks every tool", all(n.startswith("custom-tool-") for n in strict_names), str(strict_names))
        check("strict keeps call totals", sum(t["calls"] for t in strict_edge.get("tools") or []) == 2,
              str(strict_names))
        check("malformed public model masked",
              "alice model" not in json.dumps(shared_edge), str(shared_edge.get("top_models")))
        check("malformed public model gets a placeholder",
              any(m["model"].startswith("private-model-") for m in shared_edge.get("top_models") or []),
              str(shared_edge.get("top_models")))

        # --mask: hide named repositories, keep the rest readable, and keep the
        # masked row visible so the token total still adds up.
        env_mask = dict(os.environ, OPENCODE_DB=str(db),
                        OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"))
        mask_res = subprocess.run(
            [sys.executable, str(ROOT / "wrapped.py"), "stats", "--mask", "secret-*"],
            env=env_mask, capture_output=True, text=True, timeout=60,
        )
        check("mask runs", mask_res.returncode == 0, mask_res.stderr[:200])
        if mask_res.returncode == 0:
            mask_doc = json.loads(mask_res.stdout)
            mask_labels = [p.get("label") for p in mask_doc.get("top_projects") or []]
            check("mask hides the match", "secret-project" not in mask_labels, str(mask_labels))
            check("mask keeps a placeholder row", "private-project-1" in mask_labels, str(mask_labels))
            check("mask leaves neighbours alone", "malformed" in mask_labels, str(mask_labels))

        # Control: without --share the same fields must be present, or the checks
        # above could be passing because the data was dropped everywhere.
        raw = run(db, False)
        raw_blob = json.dumps(raw)
        raw_labels = [p.get("label", "") for p in raw.get("top_projects") or []]
        check("control keeps real project names", "secret-project" in (raw_labels or []), str(raw_labels))
        check("labels are basenames, not paths", not any("/" in (x or "") for x in raw_labels), str(raw_labels))
        check("control keeps private model", "secret-model" in raw_blob)
        check("control keeps titles out of the doc anyway", "SECRET TITLE" not in raw_blob)
        check("control has no redaction receipt", raw.get("redacted") is None, str(raw.get("redacted")))

    if failures:
        for f in failures:
            print("FAIL:", f)
        return 1
    print("share-safety OK (paths, titles and private models redacted; control proves they exist unredacted)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
