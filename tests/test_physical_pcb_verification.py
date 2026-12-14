"""Tests for auditable physical PCB revision evidence."""
import base64
import hashlib

from app.services.diagnostics.physical_pcb_verification import (
    PhysicalPCBVerificationService,
)


def test_device_reference_matches_remote_workstation_stable_id():
    assert PhysicalPCBVerificationService.device_reference("usb:1234") == hashlib.sha256(
        b"usb:1234"
    ).hexdigest()[:16]


def test_qr_session_evidence_keeps_identity_provenance_and_requires_independent_review(tmp_path):
    service = PhysicalPCBVerificationService(tmp_path / "penrose.sqlite3")
    image = b"\x89PNG\r\n\x1a\n" + b"test-image-bytes"
    payload = {
        "device_ref": "qr-rs-0123456789abcdef",
        "remote_session_id": "rs-0123456789abcdef",
        "identity_source": "qr_agent_reported_model_and_technician_variant_pending_review",
        "manufacturer": "Example",
        "model": "Phone X",
        "variant": "Global",
        "board_revision": "REV-A",
        "pcb_marking": "MAIN REV A",
        "source_url": "https://example.com/service-manual",
        "source_title": "Manufacturer service manual",
        "image_base64": base64.b64encode(image).decode("ascii"),
    }
    record = service.submit(
        payload,
        actor="technician-1",
        detected_identity={
            "manufacturer": "Example",
            "model": "Phone X",
            "variant": "Global",
        },
    )
    assert record["status"] == "pending"
    assert record["remote_session_id"] == "rs-0123456789abcdef"
    assert record["identity_source"] == "qr_agent_reported_model_and_technician_variant_pending_review"
    assert record["device_ref"] == "qr-rs-0123456789abcdef"

    approved = service.approve(
        record["id"],
        verifier="administrator-2",
        confirm=True,
        verification_reference="https://example.com/board-revision-reference",
        verification_notes="Compared the physical PCB marking and handset identity against the manufacturer reference.",
    )
    assert approved["status"] == "approved"
    assert approved["verifier"] == "administrator-2"


def test_qr_session_id_must_be_well_formed(tmp_path):
    service = PhysicalPCBVerificationService(tmp_path / "penrose.sqlite3")
    payload = {
        "device_ref": "qr-rs-0123456789abcdef",
        "remote_session_id": "not-a-session",
        "identity_source": "qr_agent_reported_model_and_technician_variant_pending_review",
        "manufacturer": "Example",
        "model": "Phone X",
        "variant": "Global",
        "board_revision": "REV-A",
        "pcb_marking": "MAIN REV A",
        "source_url": "https://example.com/service-manual",
        "source_title": "Manufacturer service manual",
        "image_base64": base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode("ascii"),
    }
    try:
        service.submit(
            payload,
            actor="technician-1",
            detected_identity={"manufacturer": "Example", "model": "Phone X", "variant": "Global"},
        )
    except ValueError as exc:
        assert "remote_session_id is invalid" in str(exc)
    else:
        raise AssertionError("invalid remote session id was accepted")
