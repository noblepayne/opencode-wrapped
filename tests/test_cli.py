#!/usr/bin/env python3
"""CLI guards: the things that must refuse, must refuse.

A guard that cannot fail is not a guard, so each case asserts the refusal and
that the protected file is unchanged.

    python3 tests/test_cli.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FAIL = []


def run(args, db=None):
    env = dict(os.environ)
    if db is not None:
        env["OPENCODE_DB"] = str(db)
        env["OPENCODE_CONFIG"] = str(Path(db).parent / "no-config.json")
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env, timeout=120)


def check(label, cond, detail=""):
    if not cond:
        FAIL.append(f"{label}: {detail}")


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        db = fixture.build(td)

        # 1. Renderers are not a privacy gate, and must not pretend to be: there
        #    is no --share flag, so asking for one fails fast.
        stats = run([str(ROOT / "wrapped.py"), "stats", "--share"], db)
        check("stats --share works", stats.returncode == 0, stats.stderr[:200])
        res = subprocess.run(
            [sys.executable, str(ROOT / "src" / "render_text.py"), "--share"],
            input=stats.stdout, capture_output=True, text=True, timeout=60,
        )
        check("renderer rejects --share", res.returncode == 2, str(res.returncode))
        check("rejection is explained", "--share" in res.stderr, res.stderr[:160])

        # 2. SQLite sidecars are part of the store. A WAL file must be protected
        #    exactly like the main database, or --force silently eats live data.
        wal = Path(str(db) + "-wal")
        wal.write_bytes(b"pretend this is a live WAL")
        before = wal.read_bytes()
        res = run([str(ROOT / "wrapped.py"), "text", "--out", str(wal), "--force"], db)
        check("refuses -wal sidecar", res.returncode == 2, str(res.returncode))
        check("-wal untouched", wal.read_bytes() == before)
        for suffix in ("-shm", "-journal"):
            side = Path(str(db) + suffix)
            side.write_bytes(b"x")
            r = run([str(ROOT / "wrapped.py"), "text", "--out", str(side), "--force"], db)
            check(f"refuses {suffix} sidecar", r.returncode == 2, str(r.returncode))
            check(f"{suffix} untouched", side.read_bytes() == b"x", str(side.read_bytes()[:20]))

        # The fake sidecars would make the next real read look like a dirty
        # database, so remove them once their guards are proven.
        for suffix in ("-wal", "-shm", "-journal"):
            Path(str(db) + suffix).unlink(missing_ok=True)

        # 3. Project names are the friends-only detail. The card must not carry
        #    them unless asked, and --share must refuse the combination rather
        #    than render a file that quietly contradicts its own redaction.
        plain = run([str(ROOT / "wrapped.py"), "html", "--demo"], db)
        check("card has no project block by default", 'class="card-projects"' not in plain.stdout, "block present")
        # The card is what gets posted, so it has to carry its own install line.
        check("card carries the run command",
              "nix run github:noblepayne/opencode-wrapped" in plain.stdout, "run line missing")
        withpj = run([str(ROOT / "wrapped.py"), "html", "--demo", "--projects"], db)
        check("--projects renders the block", 'class="card-projects"' in withpj.stdout, withpj.stderr[:200])
        check("--projects keeps real labels", "lattice" in withpj.stdout, "demo label missing")
        refused = run([str(ROOT / "wrapped.py"), "html", "--demo", "--share", "--projects"], db)
        check("--share refuses --projects", refused.returncode == 2, str(refused.returncode))
        check("refusal names the conflict", "--projects" in refused.stderr and "--share" in refused.stderr, refused.stderr[:200])

        # 4. An ordinary existing file is only overwritten on request, and
        #    --force actually does it.
        plain = td / "report.txt"
        plain.write_bytes(b"sentinel")
        res = run([str(ROOT / "wrapped.py"), "text", "--out", str(plain)], db)
        check("refuses existing output", res.returncode == 2, str(res.returncode))
        check("existing output untouched", plain.read_bytes() == b"sentinel")
        res = run([str(ROOT / "wrapped.py"), "text", "--out", str(plain), "--force"], db)
        check("--force overwrites", res.returncode == 0, res.stderr[:160])
        check("--force writes the report", b"opencode wrapped" in plain.read_bytes(),
              plain.read_bytes()[:40].decode("utf-8", "replace"))

        # 5. --force must not overwrite a store that was just read.
        legacy = td / "legacy.db"
        legacy.write_bytes(b"legacy store bytes")
        res = run([str(ROOT / "wrapped.py"), "stats", "--legacy-store", str(legacy),
                   "--out", str(legacy), "--force"], db)
        check("refuses to overwrite legacy store", res.returncode == 2, str(res.returncode))
        check("legacy store untouched", legacy.read_bytes() == b"legacy store bytes")
        legacy_dir = td / "legacy-store"
        legacy_dir.mkdir()
        res = run([str(ROOT / "wrapped.py"), "stats", "--legacy-store", str(legacy_dir),
                   "--out", str(legacy_dir / "report.txt"), "--force"], db)
        check("refuses to write inside legacy store", res.returncode == 2, str(res.returncode))
        check("no file written inside store", not (legacy_dir / "report.txt").exists())

        # 6. The card command needs a browser. Never let it fail with a traceback
        #    or silently write nothing when none is on PATH.
        env = dict(os.environ, OPENCODE_DB=str(db), OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"),
                   PATH="/nonexistent", OPENCODE_WRAPPED_BROWSER="")
        res = subprocess.run([sys.executable, str(ROOT / "wrapped.py"), "card",
                              "--out", str(td / "card.png")],
                             env=env, capture_output=True, text=True, timeout=120)
        check("card without browser fails", res.returncode == 2, str(res.returncode))
        check("card error names the browser", "Chrome" in res.stderr or "Chromium" in res.stderr,
              res.stderr[:200])
        check("card writes nothing on failure", not (td / "card.png").exists())

        # 7. --open writes the page and hands it to the browser. BROWSER=true
        #    keeps the test off the desktop.
        opened = td / "opened.html"
        env_open = dict(os.environ, OPENCODE_DB=str(db),
                        OPENCODE_CONFIG=str(Path(db).parent / "no-config.json"),
                        BROWSER="/bin/true")
        res = subprocess.run([sys.executable, str(ROOT / "wrapped.py"), "html", "--demo",
                              "--share", "--open", "--out", str(opened)],
                             env=env_open, capture_output=True, text=True, timeout=120)
        check("--open writes the page", res.returncode == 0 and opened.exists(), res.stderr[:200])
        check("--open page has the buttons", 'id="save-card"' in opened.read_text())

        # 8. A symlink to the store is the store.
        link = td / "link.db"
        link.symlink_to(db)
        target = Path(str(db))
        before = target.stat().st_size
        res = run([str(ROOT / "wrapped.py"), "text", "--out", str(link), "--force"], db)
        check("refuses symlink to store", res.returncode == 2, str(res.returncode))
        check("symlink target untouched", target.stat().st_size == before,
              f"{before} -> {target.stat().st_size}")
        check("symlink itself untouched", link.is_symlink())

    # Card-only HTML is the screenshot surface: no page below it, no page padding.
    sys.path.insert(0, str(ROOT / "src"))
    import demo  # noqa: E402
    import render_html  # noqa: E402

    card_only = render_html.render(demo.build(True), card_only=True)
    full = render_html.render(demo.build(True))
    check("card-only has no page", '<section class="rest">' not in card_only)
    check("card-only marks the body", 'class="card-only"' in card_only)
    check("full page has the save button", 'id="save-card"' in full)
    check("full page has the snapshot script", "<script>" in full)
    check("card-only has no button", 'id="save-card"' not in card_only)
    check("card-only has no script", "<script>" not in card_only)

    print("\n".join(f"FAIL {f}" for f in FAIL) if FAIL else "cli guards OK")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
