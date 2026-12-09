"""Tests for Penrose Intelligence Phase 1 hybrid orchestration."""
import pytest

from app.services.intelligence.service import (
    IntelligenceError,
    PenroseIntelligence,
    _safe_context,
)


class FakeCloud:
    def __init__(self, configured=False, answer="Cloud analysis"):
        self.enabled = configured
        self.answer = answer
        self.messages = None

    def configured(self):
        return self.enabled

    def complete(self, messages):
        self.messages = messages
        return self.answer


def test_local_assistant_runs_specialists_without_cloud():
    assistant = PenroseIntelligence(cloud=FakeCloud())
    result = assistant.chat(message="My phone is not detected over Wi-Fi ADB")

    assert result["provider"] == "local"
    assert result["execution"] == "analysis_only"
    assert "connectivity-specialist" in result["specialists"]
    assert "authorisation" in result["answer"].lower()


def test_hybrid_cloud_receives_bounded_context_and_local_analysis():
    cloud = FakeCloud(configured=True, answer="Evidence-led answer")
    assistant = PenroseIntelligence(cloud=cloud)
    result = assistant.chat(
        message="Explain this battery result",
        context={"battery": {"level_percent": 42}, "ignored": "secret"},
        history=[{"role": "user", "content": "Earlier question"}],
    )

    assert result["provider"] == "cloud+local"
    assert result["answer"] == "Evidence-led answer"
    assert "battery" in cloud.messages[-1]["content"]
    assert "secret" not in str(cloud.messages)


def test_cloud_failure_falls_back_to_local():
    class BrokenCloud(FakeCloud):
        def complete(self, messages):
            raise IntelligenceError("unavailable")

    result = PenroseIntelligence(cloud=BrokenCloud(configured=True)).chat(
        message="How do I diagnose storage?"
    )
    assert result["provider"] == "local"
    assert result["cloud_status"] == "fallback"
    assert "cloud_note" in result["analysis"]


def test_rejects_oversized_message_and_bad_context():
    assistant = PenroseIntelligence(cloud=FakeCloud())
    with pytest.raises(IntelligenceError, match="too long"):
        assistant.chat(message="x" * 4001)
    with pytest.raises(IntelligenceError, match="JSON object"):
        _safe_context(["not", "an", "object"])


def test_context_allowlist_drops_unapproved_fields():
    assert _safe_context({"battery": {"level": 80}, "password": "secret"}) == {
        "battery": {"level": 80}
    }


def test_local_analysis_uses_only_supplied_battery_and_storage_evidence():
    result = PenroseIntelligence(cloud=FakeCloud()).chat(
        message="Please review this phone snapshot",
        context={
            "battery": {"level_percent": 12, "health": "overheat", "temperature_tenths_c": 470},
            "storage": {"used_percent": 96},
            "device": {"model": "SM-M135FU"},
        },
    )
    analysis = result["analysis"]
    combined = " ".join(
        finding
        for specialist in analysis["specialists"]
        for finding in specialist["findings"]
    ).lower()
    assert "low battery" in combined
    assert "45°c" in combined
    assert "high storage use" in combined
    assert "sm-m135fu" in combined


def test_rate_limit_is_enforced_per_actor():
    assistant = PenroseIntelligence(cloud=FakeCloud(), clock=lambda: 10.0)
    for _ in range(20):
        assistant.chat(message="hello", actor="tech-1")
    with pytest.raises(IntelligenceError, match="rate limit"):
        assistant.chat(message="hello", actor="tech-1")
