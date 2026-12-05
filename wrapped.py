#!/usr/bin/env python3
"""opencode-wrapped: CLI glue.

    python3 wrapped.py [stats|text|html] [--share] [--out FILE] [--force] [--demo]

`command` defaults to `text`, so a bare invocation prints the report.

Query layer: src/stats.py. Renderers: src/render_text.py, src/render_html.py. Contract: contract.json.
This file only routes; it must not compute a number or touch the database.
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

# Absolute-path spans in exception text. Deliberately simple: a slash followed by
# non-space, non-quote characters. Each match becomes its basename, so an error
# can never leak a home directory into an otherwise share-safe run.
_ABS_PATH = re.compile(r"/[^\s'\"]+")
# A quoted span containing a slash: covers paths with spaces inside, which the
# regex above would cut at the first space and leak the tail of.
_QUOTED_PATH = re.compile(r"(['\"])([^'\"]*/[^'\"]*)\1")


def _error_message(exc: BaseException) -> str:
    """One line, no absolute paths: the exception text made share-safe."""
    message = " ".join(str(exc).split()) or exc.__class__.__name__
    message = _QUOTED_PATH.sub(lambda m: m.group(1) + os.path.basename(m.group(2)) + m.group(1), message)
    return _ABS_PATH.sub(lambda m: os.path.basename(m.group(0)), message)


def _default_config() -> str:
    """OpenCode's config, used only to dereference model aliases. Optional."""
    return os.environ.get(
        "OPENCODE_CONFIG", str(Path.home() / ".config" / "opencode" / "opencode.json")
    )


def load_stats(share: bool, demo: bool = False, year=None, all_time: bool = False,
               include_cost: bool = False, config_path: str | None = None,
               strict: bool = False, masks: list[str] | None = None,
               legacy_paths: list[str] | None = None) -> dict:
    if demo:
        import demo as demo_data  # noqa: E402

        doc = demo_data.build(share_safe=share, strict=strict, masks=masks)
        if not include_cost:
            doc.pop("by_source", None)
        return doc

    import legacy as legacy_store  # noqa: E402
    import stats  # noqa: E402  (path inserted above)

    legacy_sessions = [
        record
        for path in (legacy_paths or [])
        for record in legacy_store.load(path)
    ]
    return stats.build(
        share_safe=share, year=year, all_time=all_time, include_cost=include_cost,
        config_path=config_path if config_path is not None else _default_config(),
        strict=strict, masks=masks, legacy=legacy_sessions,
    )


BROWSERS = (
    "google-chrome-stable",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "chrome",
)


def _find_browser() -> str:
    """A browser for the card. Nix provides one via the card app; otherwise PATH."""
    explicit = os.environ.get("OPENCODE_WRAPPED_BROWSER")
    if explicit:
        return explicit
    for name in BROWSERS:
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError(
        "no Chrome or Chromium found; install one or set OPENCODE_WRAPPED_BROWSER"
    )


def _check_output_path(out_path: Path, force: bool, inputs=()) -> None:
    """Refuse to clobber a store that was read, or any existing file without --force."""
    import stats  # noqa: E402  (path inserted above)

    db_path = Path(stats.DB_PATH).expanduser()
    # A SQLite store is in WAL mode: -wal, -shm and -journal are live parts of
    # it. Overwriting one silently corrupts or discards the database.
    guarded_files = [db_path]
    guarded_dirs = []
    for raw in inputs:
        path = Path(raw).expanduser()
        if path.is_dir():
            guarded_dirs.append(path)
        else:
            guarded_files.append(path)
    guarded_files = [
        candidate
        for path in guarded_files
        for candidate in (path, *(Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal")))
    ]

    resolved_out = out_path.resolve()
    for directory in guarded_dirs:
        root = directory.resolve()
        if resolved_out == root or root in resolved_out.parents:
            raise RuntimeError(
                "refusing to write inside the legacy store; choose a different --out path"
            )
    for guarded_path in guarded_files:
        same = resolved_out == guarded_path.resolve()
        if not same and out_path.exists() and guarded_path.exists():
            try:
                same = os.path.samefile(out_path, guarded_path)
            except OSError:
                same = False
        if same:
            raise RuntimeError(
                "refusing to overwrite a store that was read; choose a different --out path"
            )
    if out_path.exists() and not force:
        raise RuntimeError(f"refusing to overwrite {out_path.name} (use --force)")


def main() -> int:
    ap = argparse.ArgumentParser(prog="wrapped")
    ap.add_argument(
        "command",
        nargs="?",
        default="text",
        choices=["stats", "text", "html", "card"],
        help="print json, text, or html, or write a card PNG (default: text)",
    )
    ap.add_argument("--share", action="store_true", help="redact project labels and private names for posting")
    ap.add_argument("--out", help="write to a file instead of stdout")
    ap.add_argument("--force", action="store_true", help="overwrite an existing --out file")
    ap.add_argument("--open", action="store_true",
                    help="open the HTML in your browser after writing it")
    ap.add_argument("--demo", action="store_true", help="use invented data")
    scope = ap.add_mutually_exclusive_group()
    scope.add_argument("--year", type=int, help="report this calendar year (default: the newest session's year)")
    scope.add_argument("--all", action="store_true", help="report every session in the store")
    ap.add_argument("--cost", action="store_true", help="include the cost-source split (an estimate)")
    ap.add_argument("--strict", action="store_true", help="with --share, also hide tool and provider names")
    ap.add_argument("--projects", action="store_true",
                    help="put top project names on the card (refused with --share)")
    ap.add_argument("--mask", action="append", metavar="GLOB",
                    help="hide projects matching a glob, e.g. 'work-*' (repeatable)")
    ap.add_argument("--legacy-store", action="append", metavar="PATH",
                    help="merge a v1 store: storage/ directory, .tar.gz, or SQLite database (repeatable)")
    ap.add_argument("--config", help="OpenCode config for alias dereferencing (default: $OPENCODE_CONFIG or ~/.config/opencode/opencode.json)")
    args = ap.parse_args()

    if args.demo and (args.year is not None or args.all):
        print("error: --demo has its own fixed dataset; drop --year or --all", file=sys.stderr)
        return 2

    if args.demo and args.legacy_store:
        print("error: --demo uses invented data; drop --legacy-store", file=sys.stderr)
        return 2

    if args.projects and args.share:
        print("error: --projects cannot be combined with --share; drop one", file=sys.stderr)
        return 2

    try:
        out_path = (
            Path(args.out).expanduser()
            if args.out
            else (
                Path("wrapped-card.png")
                if args.command == "card"
                else (
                    Path(tempfile.mkdtemp(prefix="opencode-wrapped-")) / "wrapped.html"
                    if args.open
                    else None
                )
            )
        )
        if out_path is not None:
            _check_output_path(out_path, args.force, args.legacy_store or ())

        doc = load_stats(
            share=args.share, demo=args.demo, year=args.year, all_time=args.all,
            include_cost=args.cost, config_path=args.config, strict=args.strict,
            masks=args.mask, legacy_paths=args.legacy_store,
        )

        if args.command == "stats":
            out = json.dumps(doc, indent=2)
        elif args.command == "text":
            import render_text as text_render

            out = text_render.render(doc)
        elif args.command == "card":
            import render_html as html_render

            html_render.card_png(doc, out_path, _find_browser(), projects=args.projects)
            print(f"wrote {out_path.name}", file=sys.stderr)
            return 0
        else:
            import render_html as html_render

            out = html_render.render(doc, projects=args.projects)

        if out_path is not None:
            out_path.write_text(out if out.endswith("\n") else out + "\n")
            print(f"wrote {out_path.name}", file=sys.stderr)
            if args.open:
                import webbrowser

                webbrowser.open(out_path.resolve().as_uri())
        else:
            print(out)
    except Exception as exc:  # one redacted line, no traceback
        print(f"error: {_error_message(exc)}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
