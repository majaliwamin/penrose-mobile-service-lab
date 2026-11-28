"""Read-only ADB/Fastboot toolchain diagnostics for the connectivity workspace.

This module reports the configured override, the resolved executable and a
bounded ``version`` line. It never runs device commands, never uses a shell and
never writes tool paths into logs or audit records.
"""

from __future__ import annotations

import subprocess

TOOL_NAMES = ("adb", "fastboot")

# ``fastboot version`` waits for a device on some builds; ``--version`` is the
# fixed, device-independent probe. Both are direct argv calls with shell=False.
VERSION_ARGS = {
    "adb": ["version"],
    "fastboot": ["--version"],
}


def _resolve(runner, executable):
    """Return ``(path, source, reason)`` across real and test runners."""
    resolver = getattr(runner, "resolve", None)
    if callable(resolver):
        path, source, reason = resolver(executable)
        return path, source, reason
    locator = getattr(runner, "locate", None)
    path = locator(executable) if callable(locator) else None
    if not path or path is True:
        return None, "unavailable", "executable was not found"
    return path, "runner", ""


def _bounded(text, limit=160):
    """Trim a local version banner without applying device-data redaction."""
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _version(runner, executable, timeout):
    """Run a fixed version probe and return a safe, bounded summary."""
    try:
        result = runner.run(executable, VERSION_ARGS[executable], timeout=timeout)
    except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
        return "", "failed", f"version probe failed: {type(exc).__name__}"

    raw = str(getattr(result, "stdout", "") or "")
    if getattr(result, "returncode", 1) != 0:
        raw = str(getattr(result, "stderr", "") or "") or raw
    for line in raw.splitlines():
        printable = "".join(char for char in str(line).strip() if char.isprintable())
        if printable:
            # Version banners are local tool metadata, not device evidence. Do
            # not apply the phone-number redactor, which would corrupt build IDs.
            return _bounded(printable), "ok", ""
    return "", "failed", "version probe returned no output"


def assess_toolchain(runner, *, timeout=5):
    """Describe both local tools without executing a device action."""
    tools = []
    configured = getattr(runner, "executable_paths", {}) or {}
    for name in TOOL_NAMES:
        path, source, reason = _resolve(runner, name)
        display = "" if not path or path is True else str(path)
        item = {
            "name": name,
            "status": "available" if display else "unavailable",
            "source": str(source or "unavailable"),
            "configured_path": str(configured.get(name, "") or ""),
            "resolved_path": display,
            "version": "",
            "version_status": "not_run",
            "detail": "",
        }
        if not display:
            item["detail"] = str(reason or "executable was not found")
            tools.append(item)
            continue
        version, version_status, problem = _version(runner, name, timeout)
        item["version"] = version
        item["version_status"] = version_status
        item["detail"] = (
            f"Resolved from {item['source']}; version probe failed: {problem}."
            if problem else
            f"Resolved from {item['source']}."
        )
        tools.append(item)
    return tools


__all__ = ["TOOL_NAMES", "assess_toolchain"]
