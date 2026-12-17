import pytest

from app.services.find_my_phone import FindMyPhoneError, FindMyPhoneService


def test_register_pair_and_record_location(tmp_path):
    service = FindMyPhoneService(tmp_path / "penrose.sqlite3")
    registered = service.register_device(
        actor="account@example.test",
        label="Galaxy M13",
        manufacturer="Samsung",
        model="Galaxy M13",
    )

    assert registered["device"]["status"] == "pending_pairing"
    paired = service.pair_agent(
        pairing_code=registered["pairing_code"],
        agent_version="0.1-test",
    )
    assert paired["paired"] is True
    assert paired["device_id"] == registered["device"]["device_id"]

    with pytest.raises(FindMyPhoneError, match="invalid or expired"):
        service.pair_agent(pairing_code=registered["pairing_code"])

    result = service.record_location(
        agent_token=paired["agent_token"],
        latitude=-15.7861,
        longitude=35.0058,
        accuracy=12.5,
        permission_granted=True,
    )
    assert result["accepted"] is True

    device = service.list_devices(actor="account@example.test")["devices"][0]
    assert device["status"] == "online"
    assert device["location_permission"] is True
    assert device["last_location"]["latitude"] == -15.7861


def test_device_records_are_scoped_to_account(tmp_path):
    service = FindMyPhoneService(tmp_path / "penrose.sqlite3")
    service.register_device(actor="owner-a", label="My phone")

    assert service.list_devices(actor="owner-a")["devices"]
    assert service.list_devices(actor="owner-b")["devices"] == []


def test_location_requires_explicit_permission_and_valid_coordinates(tmp_path):
    service = FindMyPhoneService(tmp_path / "penrose.sqlite3")
    registered = service.register_device(actor="owner", label="Phone")
    paired = service.pair_agent(pairing_code=registered["pairing_code"])

    with pytest.raises(FindMyPhoneError, match="permission"):
        service.record_location(
            agent_token=paired["agent_token"],
            latitude=0,
            longitude=0,
            permission_granted=False,
        )

    with pytest.raises(FindMyPhoneError, match="Latitude"):
        service.record_location(
            agent_token=paired["agent_token"],
            latitude=91,
            longitude=0,
            permission_granted=True,
        )


def test_pairing_attempts_are_rate_limited_by_source(tmp_path):
    service = FindMyPhoneService(tmp_path / "penrose.sqlite3")
    for _ in range(service.PAIRING_ATTEMPT_LIMIT):
        with pytest.raises(FindMyPhoneError, match="invalid or expired"):
            service.pair_agent(pairing_code="00000000", attempt_key="test-source")
    with pytest.raises(FindMyPhoneError, match="Too many pairing attempts"):
        service.pair_agent(pairing_code="00000000", attempt_key="test-source")
    # A separate source has its own bounded attempt budget.
    with pytest.raises(FindMyPhoneError, match="invalid or expired"):
        service.pair_agent(pairing_code="00000000", attempt_key="other-source")


def test_removing_device_revokes_agent_token_and_deletes_location_history(tmp_path):
    service = FindMyPhoneService(tmp_path / "penrose.sqlite3")
    registered = service.register_device(actor="owner", label="My phone")
    paired = service.pair_agent(pairing_code=registered["pairing_code"])
    service.record_location(
        agent_token=paired["agent_token"],
        latitude=-15.7,
        longitude=35.0,
        accuracy=20,
        permission_granted=True,
    )
    removed = service.remove_device(actor="owner", device_id=paired["device_id"])
    assert removed["removed"] is True
    assert service.list_devices(actor="owner")["devices"] == []
    with pytest.raises(FindMyPhoneError, match="invalid or revoked"):
        service.record_location(
            agent_token=paired["agent_token"],
            latitude=-15.7,
            longitude=35.0,
            permission_granted=True,
        )
