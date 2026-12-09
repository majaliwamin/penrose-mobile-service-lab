import pytest

from app.services.diagnostics.scpi_profiles import SCPIReadProfile, SCPIReadSession


class FakeSCPIResource:
    def __init__(self, responses):
        self.responses = responses
        self.commands = []

    def query(self, command):
        self.commands.append(command)
        return self.responses[command]


def test_scpi_profile_rejects_write_and_multi_command_payloads():
    for command in ("VOLT 5", "VOLT?;*RST", "VOLT?\\n*RST", "OUTP ON"):
        with pytest.raises(ValueError, match="read-only query"):
            SCPIReadProfile("test", "Acme", {"voltage": (command, "V")})


def test_scpi_session_identifies_exact_approved_family_before_reading():
    profile = SCPIReadProfile(
        "acme-meter-v1", "Acme Model 123",
        {"voltage": ("MEAS:VOLT?", "V"), "current": ("MEAS:CURR?", "A")},
    )
    resource = FakeSCPIResource({"*IDN?": "Acme,Model 123,SN001,1.0", "MEAS:VOLT?": "4.98"})
    session = SCPIReadSession(resource, profile)
    assert session.read("voltage").status == "blocked"
    assert session.identify().startswith("Acme,Model 123")
    reading = session.read("voltage")
    assert (reading.value, reading.unit, reading.status) == (4.98, "V", "instrument")
    assert resource.commands == ["*IDN?", "MEAS:VOLT?"]


def test_scpi_session_rejects_mismatched_instrument_identity():
    profile = SCPIReadProfile("acme-meter-v1", "Acme Model 123",
                              {"voltage": ("MEAS:VOLT?", "V")})
    resource = FakeSCPIResource({"*IDN?": "UnknownVendor,ModelX,SN1,1.0"})
    session = SCPIReadSession(resource, profile)
    with pytest.raises(ValueError, match="does not match"):
        session.identify()
    assert resource.commands == ["*IDN?"]


def test_scpi_session_rejects_unapproved_metrics_and_non_numeric_readings():
    profile = SCPIReadProfile("acme-meter-v1", "Acme Model 123",
                              {"voltage": ("MEAS:VOLT?", "V"), "current": ("MEAS:CURR?", "A")})
    resource = FakeSCPIResource({"*IDN?": "Acme Model 123,SN001", "MEAS:VOLT?": "nan"})
    session = SCPIReadSession(resource, profile)
    session.identify()
    assert session.read("arbitrary_command").status == "unsupported"
    assert session.read("voltage").status == "error"
    assert resource.commands == ["*IDN?", "MEAS:VOLT?"]
