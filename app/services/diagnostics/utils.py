"""Small parsing helpers shared by diagnostic modules."""

import re


def first_int(pattern, text, flags=re.MULTILINE):
    match = re.search(pattern, text or "", flags)
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def first_float(pattern, text, flags=re.MULTILINE):
    match = re.search(pattern, text or "", flags)
    if not match:
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def lines_with(text, *needles):
    lowered = [needle.lower() for needle in needles]
    return [
        line.strip() for line in (text or "").splitlines()
        if any(needle in line.lower() for needle in lowered)
    ]


__all__ = ["first_float", "first_int", "lines_with"]
