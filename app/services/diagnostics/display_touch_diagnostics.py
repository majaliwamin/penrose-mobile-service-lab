"""Guided display/touch checks with technician-entered outcomes only."""

from .models import TestResult, detected, manual, unavailable

GUIDED_CHECKS = [
    ("display.uniformity", "Display uniformity", ["Use a neutral grey/white test image.", "Inspect for dark bands, patches or severe unevenness."]),
    ("display.dead_pixels", "Dead or stuck pixels", ["Use a pixel pattern test.", "Record count and location without capturing personal content."]),
    ("display.colour", "Colour reproduction", ["Compare with a known-good reference display if available."]),
    ("display.brightness", "Brightness control", ["Vary brightness through the full range and observe response."]),
    ("touch.response", "Touchscreen response", ["Test each area of the digitizer with a stylus or clean finger."]),
    ("touch.multitouch", "Multi-touch", ["Use a multi-touch test utility that does not record screens."]),
    ("display.rotation", "Screen rotation", ["Rotate the device and observe automatic orientation response."]),
    ("sensor.proximity_guided", "Proximity sensor behaviour", ["Cover and uncover the proximity sensor during a call or test app."]),
    ("sensor.ambient_light_guided", "Ambient light response", ["Vary ambient light and observe automatic brightness response."]),
]


def collect_display_touch(gateway, serial, observations=None):
    """Return manual test prompts; no screen capture or input injection is performed."""
    observations = observations or {}
    wm = gateway.adb.shell(serial, ["wm", "size"])
    rotation = gateway.adb.shell(serial, ["settings", "get", "system", "user_rotation"])
    state_evidence = []
    if wm.ok and wm.stdout.strip():
        state_evidence.append(detected("display_size", wm.stdout.strip().splitlines()[0], "adb_shell_wm", "medium"))
    else:
        state_evidence.append(unavailable("display_size", "adb_shell_wm", "Display size is not exposed."))
    if rotation.ok and rotation.stdout.strip():
        state_evidence.append(detected("user_rotation", rotation.stdout.strip(), "adb_settings_get", "medium"))
    else:
        state_evidence.append(unavailable("user_rotation", "adb_settings_get", "Rotation setting is not exposed."))

    tests = [TestResult(
        key="display.state",
        module="display_touch",
        title="Display configuration",
        status="passed" if any(item.status == "detected" for item in state_evidence) else "unsupported",
        severity="info",
        observed_evidence=state_evidence,
        limitations=["No screen capture or image retention is used."],
        physical_inspection_required="no",
    )]
    for key, title, instructions in GUIDED_CHECKS:
        answer = observations.get(key)
        evidence = manual(key, answer, confidence="high") if answer else manual(
            key, "awaiting technician result", confidence="low"
        )
        tests.append(TestResult(
            key=key,
            module="display_touch",
            title=title,
            status="manual",
            severity="info",
            observed_evidence=[evidence],
            instructions=instructions,
            limitations=["Automated verification is unavailable; record a manual observation."],
            recommended_inspection_steps=["Record pass/fail and concise notes in the technician observations field."],
            required_tools=["Known-good test pattern (displayed only)", "Clean stylus (optional)"],
            physical_inspection_required="yes",
        ))
    return tests


__all__ = ["GUIDED_CHECKS", "collect_display_touch"]
