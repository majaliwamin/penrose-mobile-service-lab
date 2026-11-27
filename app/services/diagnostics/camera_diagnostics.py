"""Camera availability detection and guided camera checks without image capture."""

from .models import TestResult, detected, manual, unavailable

GUIDED_CHECKS = [
    ("camera.rear", "Rear camera", ["Open the camera app and verify a clear preview.", "Do not save images; use the preview only."]),
    ("camera.front", "Front camera", ["Verify the front camera preview and basic focus."]),
    ("camera.autofocus", "Autofocus", ["Focus near and far subjects using the preview only."]),
    ("camera.flash", "Flash/torch", ["Confirm flash operates in a safe, controlled setting."]),
    ("camera.app_errors", "Camera application errors", ["Record any repeatable error message text without personal content."]),
]


def collect_camera(gateway, serial, observations=None):
    """Return camera feature detection plus manual checks; no images are captured."""
    observations = observations or {}
    features = gateway.adb.shell(serial, ["pm", "list", "features"])
    evidence = []
    if features.ok:
        lines = [line.strip() for line in features.stdout.splitlines() if "camera" in line.lower()]
        rear = any("camera" in line.lower() and "front" not in line.lower() for line in lines)
        front = any("front" in line.lower() and "camera" in line.lower() for line in lines)
        evidence.append(detected("camera_feature_lines", len(lines), "pm_list_features", "medium",
                                 raw="\n".join(lines) if lines else "no camera features"))
        evidence.append(detected("rear_camera_feature", rear, "pm_list_features", "medium"))
        evidence.append(detected("front_camera_feature", front, "pm_list_features", "medium"))
    else:
        evidence.append(unavailable("camera_features", "pm_list_features",
                                    features.stderr.strip() or "Unavailable.", status="error"))
    evidence.append(unavailable(
        "image_capture", "diagnostic_policy",
        "No image capture is performed; any capture requires explicit technician action and retention policy.",
        status="unsupported",
    ))

    tests = [TestResult(
        key="camera.features",
        module="camera",
        title="Declared camera features",
        status="passed" if any(item.status == "detected" for item in evidence) else "unsupported",
        severity="info",
        observed_evidence=evidence,
        limitations=["Declared features do not verify module function."],
        physical_inspection_required="no",
    )]
    for key, title, instructions in GUIDED_CHECKS:
        answer = observations.get(key)
        tests.append(TestResult(
            key=key,
            module="camera",
            title=title,
            status="manual",
            severity="info",
            observed_evidence=[manual(key, answer or "awaiting technician result",
                                      confidence="high" if answer else "low")],
            instructions=instructions,
            limitations=["Guided visual check; no image is stored."],
            recommended_inspection_steps=["Record a concise pass/fail observation."],
            required_tools=["Known-good lighting"],
            physical_inspection_required="yes",
        ))
    return tests


__all__ = ["GUIDED_CHECKS", "collect_camera"]
