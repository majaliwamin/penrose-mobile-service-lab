"""Summarise repeated USB enumeration observations without identifying a handset.

Only scan outcomes and device counts are retained. This is host-side evidence,
not a cable, connector, battery or motherboard electrical test.
"""
from __future__ import annotations

from itertools import pairwise


def summarize_usb_stability(history):
    """Classify repeated USB scans; failed scans remain unknown observations."""
    if history is None:
        history = []
    if not isinstance(history, list):
        raise TypeError("usb_discovery_history must be a list")
    if len(history) > 30:
        raise ValueError("at most 30 USB discovery observations may be submitted")

    completed = []
    failed_count = 0
    for index, snapshot in enumerate(history):
        if not isinstance(snapshot, dict):
            raise TypeError(f"USB discovery observation {index} must be an object")
        status = str(snapshot.get("scan_status", "")).strip().lower()
        devices = snapshot.get("detected_devices", [])
        if not isinstance(devices, list):
            raise TypeError("USB discovery detected_devices must be a list")
        if len(devices) > 100:
            raise ValueError("a USB discovery observation may contain at most 100 devices")
        if status == "completed":
            completed.append(bool(devices))
        else:
            # Errors, unavailable backends and omitted status are unknown, not empty.
            failed_count += 1

    positive = sum(completed)
    empty = len(completed) - positive
    transitions = sum(left != right for left, right in pairwise(completed))

    if not history:
        status = "not_provided"
        interpretation = "No repeated USB discovery observations were supplied."
    elif len(completed) < 2:
        status = "insufficient_observations"
        interpretation = (
            "At least two completed scans are needed to assess enumeration stability."
            if completed else
            "No completed USB scan is available; host detection remains unknown."
        )
    elif positive and empty:
        status = "intermittent_enumeration"
        interpretation = (
            "Completed scans alternated between detecting and not detecting a supported "
            "interface. This indicates intermittent host enumeration only; it does not "
            "identify the cable, port, connector or board as faulty."
        )
    elif positive:
        status = "consistently_visible"
        interpretation = (
            "Every completed scan observed at least one supported interface during "
            "the sampled period."
        )
    else:
        status = "no_supported_interface_observed"
        interpretation = (
            "Completed scans found no supported interface. This does not prove that "
            "the phone is electrically dead or that the physical USB path is unavailable."
        )

    return {
        "status": status,
        "observation_count": len(history),
        "completed_scan_count": len(completed),
        "unknown_or_failed_scan_count": failed_count,
        "positive_scan_count": positive,
        "empty_scan_count": empty,
        "completed_scan_transitions": transitions,
        "interpretation": interpretation,
        "evidence_origin": "client_submitted_repeated_scan_observations",
        "trusted_as_server_verified": False,
    }


__all__ = ["summarize_usb_stability"]
