import base64

import pytest

from app.services.diagnostics.thermal_image_evidence import (
    ThermalEvidenceError,
    ingest_thermal_image,
)


# Minimal PNG with a valid signature and IHDR dimensions; pixel decoding is not claimed.
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (2).to_bytes(4, "big") + (3).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00"


def payload(**overrides):
    value = {
        "image_base64": base64.b64encode(PNG).decode("ascii"),
        "mime_type": "image/png",
        "instrument": "Thermal camera export",
        "annotations": [{"x": 0.25, "y": 0.75, "label": "Warm region"}],
    }
    value.update(overrides)
    return value


def test_accepts_visual_evidence_without_inventing_temperature():
    result = ingest_thermal_image(payload())
    assert result["status"] == "accepted_visual_evidence"
    assert result["dimensions"] == {"width": 2, "height": 3}
    assert result["thermal_data_mode"] == "visual_only"
    assert result["annotations"][0]["temperature_c"] is None
    assert len(result["sha256"]) == 64
    assert "storage service" in result["limitations"][-1]


def test_numeric_annotation_is_explicitly_unverified():
    result = ingest_thermal_image(payload(annotations=[{"x": 0.1, "y": 0.2, "temperature_c": 41.5}]))
    assert result["annotations"][0]["temperature_source"] == "technician_supplied_external_readout"


@pytest.mark.parametrize("changes", [
    {"mime_type": "image/jpeg"},
    {"image_base64": "not base64"},
    {"instrument": ""},
    {"annotations": [{"x": 1.2, "y": 0.5}]},
    {"annotations": [{"x": float("nan"), "y": 0.5}]},
    {"capture_context": {"emissivity": float("inf")}},
])
def test_rejects_invalid_or_unsafe_evidence(changes):
    with pytest.raises(ThermalEvidenceError):
        ingest_thermal_image(payload(**changes))


def test_rejects_excessive_image_payload():
    large = b"\x89PNG\r\n\x1a\n" + b"x" * (701 * 1024)
    with pytest.raises(ThermalEvidenceError):
        ingest_thermal_image(payload(image_base64=base64.b64encode(large).decode("ascii")))
