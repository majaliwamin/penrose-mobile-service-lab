"""Generate a lightweight Python package inventory for this project.

This is a software bill of materials snapshot, not a legal licence audit and
not a full CycloneDX/SPDX document. It uses only the standard library.
"""

import argparse
import json
import platform
import sys
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

DIRECT_DEPENDENCIES = {
    "SQLAlchemy": "required - repository persistence",
    "alembic": "required - schema migrations",
    "PySide6": "optional [ui] - desktop workspace",
    "construct": "optional [tools] - reserved for future binary parsers",
    "protobuf": "optional [tools] - reserved for future payload parsing",
    "lz4": "optional [tools] - reserved for compressed payload support",
    "zstandard": "optional [tools] - reserved for compressed payload support",
    "pytest": "optional [test] - test runner",
    "ruff": "development - linting",
}

OPTIONAL_EXTERNAL_UTILITIES = [
    {"name": "adb", "purpose": "Phase 6 read-only diagnostics", "license": "See Android SDK Platform Tools distribution"},
    {"name": "fastboot", "purpose": "Phase 6 read-only device enumeration", "license": "See Android SDK Platform Tools distribution"},
    {"name": "payload-dumper-go", "purpose": "Optional payload.bin partition enumeration", "license": "See upstream distribution"},
    {"name": "unzip / tar / gzip", "purpose": "Manual archive inspection outside the application", "license": "See operating system distribution"},
]


def license_for(distribution):
    license_expression = distribution.metadata.get("License-Expression")
    if license_expression:
        return license_expression
    legacy_license = distribution.metadata.get("License")
    if legacy_license:
        return " ".join(legacy_license.split())
    for classifier in distribution.metadata.get_all("Classifier") or []:
        if classifier.startswith("License ::"):
            return classifier.rsplit("::", 1)[-1].strip()
    return "UNKNOWN"


def collect():
    installed = []
    for distribution in metadata.distributions():
        name = distribution.metadata.get("Name")
        if not name:
            continue
        installed.append({
            "name": name,
            "version": distribution.version,
            "license": license_for(distribution),
            "required_by": DIRECT_DEPENDENCIES.get(name, "transitive or environment package"),
        })
    installed.sort(key=lambda item: item["name"].lower())
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "direct_dependencies": DIRECT_DEPENDENCIES,
        "optional_external_utilities": OPTIONAL_EXTERNAL_UTILITIES,
        "installed_distributions": installed,
    }


def markdown_cell(value):
    return str(value).replace("|", "\\|")


def render_markdown(data):
    lines = [
        "# Software bill of materials snapshot",
        "",
        f"Generated: `{data['generated_at']}`",
        "",
        f"Python: `{data['python']}`  ",
        f"Platform: `{data['platform']}`",
        "",
        "## Installed Python distributions",
        "",
        "| Package | Version | Licence metadata | Relationship |",
        "| --- | --- | --- | --- |",
    ]
    for item in data["installed_distributions"]:
        lines.append(
            f"| {markdown_cell(item['name'])} | {markdown_cell(item['version'])} | "
            f"{markdown_cell(item['license'])} | {markdown_cell(item['required_by'])} |"
        )
    lines.extend(["", "## Optional external utilities (not bundled)", "", "| Utility | Purpose | Licence source |", "| --- | --- | --- |"])
    for item in data["optional_external_utilities"]:
        lines.append(
            f"| {markdown_cell(item['name'])} | {markdown_cell(item['purpose'])} | "
            f"{markdown_cell(item['license'])} |"
        )
    lines.extend([
        "",
        (
            "Licence text is reported from installed package metadata and may be "
            "incomplete. Consult the upstream project for authoritative terms."
        ),
        "",
    ])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--output", type=Path, help="Write to this file instead of stdout")
    args = parser.parse_args(argv)

    data = collect()
    content = json.dumps(data, indent=2, ensure_ascii=False) if args.format == "json" else render_markdown(data)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content + "\n", encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
