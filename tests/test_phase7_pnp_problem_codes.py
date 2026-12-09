"""Tests for Windows PnP problem-code interpretation."""
from app.services.connectivity.pnp_problem_codes import interpret_problem_code


def test_no_problem_code_is_not_an_error():
    assert interpret_problem_code(0) == {
        "code": 0, "category": "none", "detail": None, "has_problem": False
    }


def test_missing_driver_code_is_actionable_but_non_destructive():
    result = interpret_problem_code(28)
    assert result["category"] == "driver_not_installed"
    assert "no driver is installed" in result["detail"].lower()
    assert result["has_problem"] is True


def test_device_reported_failure_is_distinguished():
    assert interpret_problem_code(43)["category"] == "device_reported_failure"


def test_unknown_code_is_not_guessed():
    result = interpret_problem_code(999)
    assert result["category"] == "windows_pnp_problem"
    assert result["has_problem"] is True


def test_invalid_values_are_unknown():
    assert interpret_problem_code("not-a-number")["category"] == "unknown"
