"""Phase 3 approved-source retrieval for Penrose Intelligence.

This module deliberately implements bounded lexical retrieval without an
external embedding service. Only explicitly approved sources are searchable.
Retrieved material is evidence for an answer, never executable instructions.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

MAX_DOCUMENT_CHARS = 40_000
MAX_QUERY_CHARS = 1_000
MAX_RESULTS = 5
_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "how", "i", "in", "is", "it", "my", "of", "on", "or", "the",
    "to", "was", "what", "when", "why", "with",
}


def _normalise(value: object, limit: int) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _terms(value: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9][a-z0-9._+-]{1,}", value.lower())
        if token not in _STOP_WORDS
    }


@dataclass(frozen=True)
class KnowledgeDocument:
    """A source with explicit approval and provenance metadata."""

    source_id: str
    title: str
    source_type: str
    content: str
    approved: bool = False
    manufacturer: str | None = None
    model: str | None = None
    version: str | None = None
    reference: str | None = None

    def safe_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "source_type": self.source_type,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "version": self.version,
            "reference": self.reference,
            "approval": "approved",
        }


# These entries describe common, non-security-sensitive diagnostic messages.
# They are intentionally generic and do not contain device-unlock guidance.
_BUILTIN = (
    KnowledgeDocument(
        "adb-unauthorized", "ADB device is unauthorized", "error_code",
        "Meaning: the ADB host has not been authorised by the Android device. "
        "Evidence: adb devices may show the transport state as unauthorized. "
        "Safe checks: unlock the handset, inspect its on-device USB debugging "
        "authorisation prompt, confirm the intended workstation, and collect a "
        "fresh read-only device list. Do not delete keys or reset device security.",
        True, reference="Android Debug Bridge device-state documentation",
    ),
    KnowledgeDocument(
        "adb-offline", "ADB device is offline", "error_code",
        "Meaning: an ADB transport is known but is not currently communicating. "
        "Possible causes include a stale transport, cable or USB-mode instability, "
        "network reachability loss, or an ADB server issue. Safe checks: compare "
        "USB and network transports, verify same-network reachability for wireless "
        "debugging, inspect cable and USB mode, then refresh the read-only status.",
        True, reference="Android Debug Bridge troubleshooting knowledge",
    ),
    KnowledgeDocument(
        "fastboot-not-detected", "Fastboot device not detected", "troubleshooting",
        "Meaning: the host has not enumerated a usable Fastboot interface. "
        "Check whether the handset is actually in its documented Fastboot mode, "
        "inspect the operating-system USB device entry and driver status, and "
        "verify the platform-tools installation. A missing device does not prove "
        "a bootloader fault. Do not issue flashing or erase commands as a test.",
        True, reference="Android platform-tools troubleshooting knowledge",
    ),
    KnowledgeDocument(
        "usb-mtp-only", "Phone appears in MTP but not ADB", "troubleshooting",
        "MTP file transfer and ADB debugging are separate USB interfaces. MTP "
        "visibility does not prove that USB debugging is enabled or that an ADB "
        "interface/driver is available. Check the selected USB mode, developer "
        "options and USB debugging setting, then inspect the host device manager "
        "and read-only ADB state. Do not infer a hardware failure from MTP alone.",
        True, reference="Android USB and ADB interface troubleshooting",
    ),
)


class KnowledgeRetriever:
    """Small, deterministic retriever over approved manuals and verified cases."""

    def __init__(self, documents: Iterable[KnowledgeDocument] = ()):
        self._documents: dict[str, KnowledgeDocument] = {}
        for document in (*_BUILTIN, *tuple(documents)):
            self.add(document)

    def add(self, document: KnowledgeDocument) -> None:
        if not isinstance(document, KnowledgeDocument):
            raise TypeError("document must be a KnowledgeDocument")
        source_id = _normalise(document.source_id, 100)
        title = _normalise(document.title, 200)
        content = _normalise(document.content, MAX_DOCUMENT_CHARS)
        if not source_id or not title or not content:
            raise ValueError("Knowledge source ID, title and content are required.")
        if document.source_type not in {"manual", "troubleshooting", "error_code", "verified_case", "firmware_metadata"}:
            raise ValueError("Unsupported knowledge source type.")
        # Unapproved material is deliberately not indexed.
        if not document.approved:
            self._documents.pop(source_id, None)
            return
        self._documents[source_id] = KnowledgeDocument(
            source_id=source_id, title=title, source_type=document.source_type,
            content=content, approved=True,
            manufacturer=_normalise(document.manufacturer, 80) or None,
            model=_normalise(document.model, 120) or None,
            version=_normalise(document.version, 80) or None,
            reference=_normalise(document.reference, 240) or None,
        )

    def search(self, query: object, *, manufacturer: str | None = None,
               model: str | None = None, limit: int = 3) -> list[dict]:
        question = _normalise(query, MAX_QUERY_CHARS)
        terms = _terms(question)
        if not terms:
            return []
        limit = max(1, min(int(limit), MAX_RESULTS))
        manufacturer_key = (manufacturer or "").strip().casefold()
        model_key = (model or "").strip().casefold()
        ranked = []
        for document in self._documents.values():
            if not document.approved:
                continue
            if document.manufacturer and manufacturer_key and document.manufacturer.casefold() != manufacturer_key:
                continue
            if document.model and model_key and document.model.casefold() != model_key:
                continue
            haystack = (document.title + " " + document.content).lower()
            matched = terms.intersection(_terms(haystack))
            if not matched:
                continue
            score = len(matched) / max(len(terms), 1)
            if any(term in document.title.lower() for term in matched):
                score += 0.35
            ranked.append((score, document))
        ranked.sort(key=lambda item: (-item[0], item[1].source_id))
        results = []
        for score, document in ranked[:limit]:
            results.append({
                **document.safe_dict(),
                "relevance": round(min(score, 1.0), 3),
                "excerpt": document.content[:1200],
            })
        return results


__all__ = ["KnowledgeDocument", "KnowledgeRetriever"]
