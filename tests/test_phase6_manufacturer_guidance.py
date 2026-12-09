"""Tests for conservative manufacturer-aware troubleshooting."""
from app.services.connectivity.manufacturer_guidance import manufacturer_guidance


def test_samsung_m13_uses_samsung_guidance():
    result = manufacturer_guidance(manufacturer="samsung", model="SM-M135FU")
    assert result["identified"] is True
    assert result["manufacturer"] == "Samsung"
    assert any("Device Manager" in item for item in result["checks"])
    assert result["read_only"] is True


def test_aliases_resolve_without_claiming_exact_model():
    result = manufacturer_guidance(manufacturer="Redmi")
    assert result["manufacturer"] == "Xiaomi / Redmi / POCO"


def test_google_pixel_guidance_is_distinct():
    result = manufacturer_guidance(manufacturer="Google", model="Pixel 8")
    assert result["manufacturer"] == "Google Pixel"


def test_unknown_vendor_gets_generic_guidance():
    result = manufacturer_guidance(manufacturer="Unknown Vendor")
    assert result["identified"] is False
    assert result["manufacturer"] is None
    assert "ambiguous" in " ".join(result["checks"]).lower()


def test_no_driver_package_or_automatic_action_is_claimed():
    for vendor in ("Samsung", "Google", "Xiaomi", "Motorola", "TECNO", "Infinix"):
        result = manufacturer_guidance(manufacturer=vendor)
        joined = " ".join(result["checks"]).lower()
        assert "automatically install" not in joined
        assert result["read_only"] is True
