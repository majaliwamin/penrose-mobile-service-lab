"""Consent-gated guided audio checks. This module never records audio by default."""

from .models import TestResult, manual, unavailable

GUIDED_CHECKS = [
    ("audio.earpiece", "Earpiece", ["Play a known tone in a private handset call or test app.", "Confirm audibility and absence of distortion."]),
    ("audio.loudspeaker", "Loudspeaker", ["Play a short test tone and listen for crackling or imbalance."]),
    ("audio.microphone", "Microphone input", ["Use a loopback test app that discards the sample after reporting level."]),
    ("audio.headphone", "Headphone/wired output", ["Connect known-good wired headphones and confirm output."]),
    ("audio.routing", "Audio routing", ["Switch between speaker, earpiece and headphones and confirm routing."]),
]

RECORDING_CHECKS = [
    ("audio.recording", "Recording path", "Explicit consent is required before any recording is attempted."),
]


def collect_audio(audio_consent=False, observations=None, consent_reference=None):
    """Return guided audio checks; recording is blocked unless consent is explicit."""
    observations = observations or {}
    tests = []
    consent_evidence = manual(
        "audio_recording_consent", bool(audio_consent), source="technician_input"
    ) if audio_consent else unavailable(
        "audio_recording_consent", "technician_input",
        "Explicit technician permission is required before audio recording; no recording was attempted.",
    )
    if consent_reference:
        consent_evidence.reason = f"Consent reference: {consent_reference}. No audio is retained by this module."
    tests.append(TestResult(
        key="audio.consent",
        module="audio",
        title="Audio recording consent",
        status="manual" if audio_consent else "unsupported",
        severity="info",
        observed_evidence=[consent_evidence],
        instructions=["Confirm authorization from the device owner before any recording-related test."],
        limitations=["No audio samples are captured, saved or transmitted by the diagnostic engine."],
        physical_inspection_required="no",
    ))
    for key, title, instructions in GUIDED_CHECKS:
        answer = observations.get(key)
        tests.append(TestResult(
            key=key,
            module="audio",
            title=title,
            status="manual",
            severity="info",
            observed_evidence=[manual(key, answer or "awaiting technician result",
                                      confidence="high" if answer else "low")],
            instructions=instructions,
            limitations=["Guided test; no audio sample is retained."],
            recommended_inspection_steps=["Record a concise pass/fail observation."],
            required_tools=["Known-good headphones or test tone source"],
            physical_inspection_required="yes",
        ))
    for key, title, reason in RECORDING_CHECKS:
        if audio_consent:
            tests.append(TestResult(
                key=key,
                module="audio",
                title=title,
                status="manual",
                severity="info",
                observed_evidence=[manual(key, observations.get(key, "awaiting technician result"),
                                          confidence="high" if observations.get(key) else "low")],
                instructions=["Use an approved test application that reports results without retaining audio."],
                limitations=["Consent granted; this module still does not store audio data."],
                recommended_inspection_steps=["Record whether the recording path behaved normally."],
                required_tools=["Approved audio test application"],
                physical_inspection_required="yes",
            ))
        else:
            tests.append(TestResult(
                key=key,
                module="audio",
                title=title,
                status="unsupported",
                severity="info",
                observed_evidence=[unavailable(key, "consent_gate", reason)],
                instructions=[],
                limitations=["Recording was not attempted."],
                physical_inspection_required="unknown",
            ))
    return tests


__all__ = ["GUIDED_CHECKS", "collect_audio"]
