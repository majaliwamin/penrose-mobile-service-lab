"""Command-line interface for read-only Android diagnostics."""

import argparse
import json
import sys
from pathlib import Path

from .engine import DEFAULT_LOG_LINES, AndroidDiagnosticEngine


def build_parser():
    parser = argparse.ArgumentParser(
        prog="android-diagnostics",
        description="Collect read-only Android diagnostics through ADB/Fastboot.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="List visible ADB and Fastboot devices.")
    mode.add_argument("--all", action="store_true", help="Diagnose every visible device.")
    mode.add_argument("--serial", metavar="SERIAL", help="Diagnose one ADB serial.")
    parser.add_argument(
        "--logs", nargs="?", const=DEFAULT_LOG_LINES, metavar="N", type=int,
        help="Include a bounded logcat excerpt of up to N lines (maximum 300).",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON (the default for reports).")
    parser.add_argument("--output", metavar="PATH", help="Write the report to a file instead of stdout.")
    return parser


def _list_devices(engine):
    adb_devices, adb_errors = engine.list_adb_devices()
    fastboot_devices, fastboot_errors = engine.list_fastboot_devices()

    for error in adb_errors + fastboot_errors:
        print("Note: " + error, file=sys.stderr)

    if not adb_devices and not fastboot_devices:
        print("No devices detected.")
        return 0

    if adb_devices:
        print("ADB devices:")
        for serial, state in adb_devices:
            print(f"  {serial}\t{state}")
    if fastboot_devices:
        print("Fastboot devices:")
        for serial in fastboot_devices:
            print(f"  {serial}\tfastboot")
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    engine = AndroidDiagnosticEngine()

    if args.list:
        return _list_devices(engine)

    if args.serial:
        include_logs = args.logs is not None
        log_lines = DEFAULT_LOG_LINES if args.logs is None else args.logs
        try:
            reports = [engine.diagnose(args.serial, include_logs=include_logs, log_lines=log_lines)]
        except ValueError as exc:
            print("Error: " + str(exc), file=sys.stderr)
            return 2
    else:
        reports = engine.diagnose_all()

    payload = [report.to_dict() for report in reports]
    text = json.dumps(payload, indent=2, ensure_ascii=False)

    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"Wrote {len(reports)} report(s) to {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
