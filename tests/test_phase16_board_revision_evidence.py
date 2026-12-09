"""Phase 16 protects exact PCB revision matching from software revision hints."""

from app.services.diagnostics.device_identification import (
    FASTBOOT_FIELDS,
    PROP_FIELDS,
    _mark_boot_revision_hint,
    _mark_physical_board_revision_unavailable,
)


def test_android_revision_properties_are_hints_not_physical_board_revision():
    assert "hardware_revision" not in PROP_FIELDS
    assert "boot_revision_hint" in PROP_FIELDS
    assert "ro.boot.revision" in PROP_FIELDS["boot_revision_hint"]

    fields = {}
    _mark_boot_revision_hint(fields, "8", "adb_shell_getprop", raw="ro.boot.revision: 8")
    _mark_physical_board_revision_unavailable(fields, "adb_shell_getprop")

    assert fields["boot_revision_hint"].status == "inferred"
    assert fields["boot_revision_hint"].value == "8"
    assert fields["hardware_revision"].status == "unavailable"
    assert "not proof" in fields["hardware_revision"].reason


def test_fastboot_hwrev_is_not_accepted_as_verified_pcb_revision():
    assert FASTBOOT_FIELDS["boot_revision_hint"] == "hwrev"
    fields = {}
    _mark_boot_revision_hint(fields, "REV_08", "fastboot_getvar", raw="hwrev: REV_08")
    _mark_physical_board_revision_unavailable(fields, "fastboot_getvar")

    assert fields["boot_revision_hint"].status == "inferred"
    assert fields["hardware_revision"].status == "unavailable"


def test_missing_revision_hint_keeps_both_values_unverified():
    fields = {}
    _mark_boot_revision_hint(fields, None, "adb_shell_getprop")
    _mark_physical_board_revision_unavailable(fields, "adb_shell_getprop")

    assert fields["boot_revision_hint"].status == "unavailable"
    assert fields["hardware_revision"].status == "unavailable"
