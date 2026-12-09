import base64
import pytest
from app.services.diagnostics.thermal_image_storage import list_thermal_images, read_thermal_image, store_thermal_image
from app.services.diagnostics.thermal_image_evidence import ThermalEvidenceError

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (2).to_bytes(4,"big") + (3).to_bytes(4,"big") + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00"
def payload(case="MNH-001"):
    return {"case_reference":case,"image_base64":base64.b64encode(PNG).decode("ascii"),
            "mime_type":"image/png","instrument":"Thermal camera export",
            "annotations":[{"x":0.4,"y":0.6,"label":"Observed warm region"}]}

def test_persists_and_lists_by_case_reference(tmp_path):
    first=store_thermal_image(payload(),tmp_path); second=store_thermal_image(payload(),tmp_path)
    assert first["storage_status"]=="persisted"
    listing=list_thermal_images(tmp_path,case_reference="mnh-001")
    assert listing["count"]==2
    assert {x["evidence_id"] for x in listing["items"]}=={first["evidence_id"],second["evidence_id"]}
    assert list_thermal_images(tmp_path,case_reference="OTHER")["count"]==0

def test_reads_original_bytes_and_rechecks_checksum(tmp_path):
    saved=store_thermal_image(payload(),tmp_path)
    result=read_thermal_image(saved["evidence_id"],tmp_path)
    assert base64.b64decode(result["image_base64"])==PNG
    assert result["evidence"]["sha256"]==saved["sha256"]

def test_rejects_invalid_case_reference(tmp_path):
    with pytest.raises(ThermalEvidenceError): store_thermal_image(payload("../outside"),tmp_path)

def test_rejects_tampered_image(tmp_path):
    saved=store_thermal_image(payload(),tmp_path)
    path=tmp_path/"thermal-evidence"/(saved["evidence_id"]+".png")
    path.write_bytes(b"tampered")
    with pytest.raises(ThermalEvidenceError): read_thermal_image(saved["evidence_id"],tmp_path)

def test_rejects_invalid_evidence_id(tmp_path):
    with pytest.raises(ThermalEvidenceError): read_thermal_image("../../etc/passwd",tmp_path)
