"""``cortex-doctor`` CLI entrypoint.

Argparse-driven, matching the rest of the project's CLI style
(cortex-intake, cortex-sync, ...). The script is the one and only
user-facing way to invoke the diagnostics; everything else is
either an importable Python API or a convenience wrapper script
that ultimately calls this.

Flags:

    --verbose, -v       Show OK and INFO rows in the human report.
    --diagnose          Deeper integrity checks (DB inspection).
    --fix               Apply safe auto-fixes after running checks.
    --json              Emit JSON instead of the human report.
    --log-file PATH     Append JSONL events to PATH.
    --log-format LEVEL  ``json`` to mirror events to stderr (the
                        default human report still goes to stdout).
    --no-color          Disable ANSI colors (also honors NO_COLOR).
    --strict            Treat WARN as ERROR for exit-code purposes.

Exit codes:
     0  ready or degraded
     1  blocked (one or more ERRORs), or strict-mode with any WARN
     2  internal error (uncaught exception in the runner itself)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cortex_doctor.report import (
    _supports_color, render_human, render_json,
)
from cortex_doctor.runner import RunOptions, run


def build_parser() -> argparse.ArgumentParser:
    """Return the configured parser. Separate function so tests can
    invoke it without ``sys.argv``."""
    parser = argparse.ArgumentParser(
        prog="cortex-doctor",
        description=(
            "Startup, bootstrap and diagnostics for the Cortex "
            "Presales stack. Verifies OS / architecture, dependency "
            "presence, workspace layout, audit DB integrity, port "
            "availability. Reports what's wrong and (with --fix) "
            "applies safe auto-fixes."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  cortex-doctor                 # human report\n"
            "  cortex-doctor -v              # include OK rows\n"
            "  cortex-doctor --diagnose      # deep integrity\n"
            "  cortex-doctor --fix           # apply safe fixes\n"
            "  cortex-doctor --json          # machine output\n"
            "  cortex-doctor --json --strict # CI-friendly\n"
        ),
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true",
        help="show OK and INFO results in the human report",
    )
    parser.add_argument(
        "--diagnose", action="store_true",
        help="enable deeper integrity checks (slower, more thorough)",
    )
    parser.add_argument(
        "--fix", action="store_true",
        help="apply safe auto-fixes (creates dirs, inits empty DBs)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="emit machine-readable JSON instead of the human report",
    )
    parser.add_argument(
        "--log-file", type=Path, default=None,
        help="append JSONL event log to this file",
    )
    parser.add_argument(
        "--log-format", choices=("none", "json"), default="none",
        help=(
            "structured-log target on stderr; 'json' mirrors events "
            "to stderr while stdout still carries the human report"
        ),
    )
    parser.add_argument(
        "--no-color", action="store_true",
        help="disable ANSI colors (also honors $NO_COLOR)",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help=(
            "treat WARN as ERROR for exit-code purposes (degraded "
            "→ exit 1)"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the exit code; ``python -m cortex_doctor``
    and the console script both call this and pass the return to
    ``sys.exit``."""
    parser = build_parser()
    args = parser.parse_args(argv)

    opts = RunOptions(
        verbose=args.verbose,
        diagnose=args.diagnose,
        fix=args.fix,
        log_file=args.log_file,
        log_format_json=(args.log_format == "json"),
        argv=argv if argv is not None else sys.argv[1:],
    )

    try:
        report = run(opts)
    except Exception as e:  # noqa: BLE001
        # Internal error in the runner itself. We surface it on
        # stderr so the user sees something — and exit 2 distinguishes
        # this from "checks ran and found problems".
        print(
            f"cortex-doctor: internal error: "
            f"{type(e).__name__}: {e}",
            file=sys.stderr,
        )
        return 2

    if args.json:
        sys.stdout.write(render_json(report))
    else:
        color = _supports_color(sys.stdout) and not args.no_color
        sys.stdout.write(render_human(
            report, verbose=args.verbose, color=color,
        ))

    if args.strict and report.status == "degraded":
        return 1
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
