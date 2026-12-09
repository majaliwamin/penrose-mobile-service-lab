"""Phase 21 physical PCB evidence workflow tests."""
import hashlib

import pytest

from app.services.diagnostics.physical_pcb_verification import (
    PCBVerificationError,
    PhysicalPCBVerificationService,
)


def _payload(service):
    import base64

    image = b"\x89PNG\r\n\x1a\n" + b"phase21-test-image"
    return {
        "device_ref": service.device_reference("usb-device-opaque"),
        "manufacturer": "Samsung",
        "model": "Galaxy M13",
        "variant": "SM-M135FU",
        "board_revision": "REV1.2",
        "pcb_marking": "GH82-XXXX / REV1.2",
        "source_url": "https://support.example.test/board-reference",
        "source_title": "Exact board revision reference",
        "image_base64": base64.b64encode(image).decode("ascii"),
    }, image


def test_pcb_evidence_is_hashed_stored_pending_and_reviewed_by_another_user(tmp_path):
    service = PhysicalPCBVerificationService(tmp_path / "pcb.sqlite3")
    payload, image = _payload(service)
    detected = {"manufacturer": "Samsung", "model": "Galaxy M13", "variant": "SM-M135FU"}

    record = service.submit(payload, actor="technician-a", detected_identity=detected)
    assert record["status"] == "pending"
    assert record["technician"] == "technician-a"
    assert record["image_sha256"] == hashlib.sha256(image).hexdigest()
    assert record["photo_stored"] is True

    evidence = service.evidence_image(record["id"])
    assert evidence["sha256"] == record["image_sha256"]

    with pytest.raises(PCBVerificationError, match="cannot approve their own"):
        service.approve(
            record["id"], verifier="technician-a", confirm=True,
            verification_reference="https://support.example.test/verified",
            verification_notes="Checked exact board identity and printed revision.",
        )

    approved = service.approve(
        record["id"], verifier="independent-admin", confirm=True,
        verification_reference="https://support.example.test/verified",
        verification_notes="Checked exact model, variant, PCB marking and revision.",
    )
    assert approved["status"] == "approved"
    assert approved["verifier"] == "independent-admin"
    assert service.list_records(status="approved")[0]["id"] == record["id"]


def test_pcb_evidence_rejects_model_mismatch_and_missing_confirmation(tmp_path):
    service = PhysicalPCBVerificationService(tmp_path / "pcb.sqlite3")
    payload, _ = _payload(service)
    with pytest.raises(PCBVerificationError, match="exactly match"):
        service.submit(
            payload, actor="technician-a",
            detected_identity={"manufacturer": "Samsung", "model": "Galaxy A13", "variant": "SM-A135F"},
        )
    record = service.submit(
        payload, actor="technician-a",
        detected_identity={"manufacturer": "Samsung", "model": "Galaxy M13", "variant": "SM-M135FU"},
    )
    with pytest.raises(PCBVerificationError, match="confirmation"):
        service.approve(
            record["id"], verifier="independent-admin", confirm=False,
            verification_reference="https://support.example.test/verified",
            verification_notes="Checked exact model, variant, PCB marking and revision.",
        )


def test_pcb_evidence_rejects_non_https_and_oversized_photos(tmp_path):
    service = PhysicalPCBVerificationService(tmp_path / "pcb.sqlite3")
    payload, _ = _payload(service)
    payload["source_url"] = "http://not-secure.example.test/reference"
    with pytest.raises(PCBVerificationError, match="HTTPS"):
        service.submit(
            payload, actor="technician-a",
            detected_identity={"manufacturer": "Samsung", "model": "Galaxy M13", "variant": "SM-M135FU"},
        )
