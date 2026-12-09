"""Tests for Phase 3 approved-source knowledge retrieval."""
import pytest

from app.services.intelligence.knowledge import KnowledgeDocument, KnowledgeRetriever


def test_builtin_error_code_retrieval_returns_provenance():
    results = KnowledgeRetriever().search("ADB unauthorized device")
    assert results
    assert results[0]["source_id"] == "adb-unauthorized"
    assert results[0]["approval"] == "approved"
    assert "authorised" in results[0]["excerpt"]


def test_unapproved_manual_is_not_indexed():
    retriever = KnowledgeRetriever([
        KnowledgeDocument("draft-1", "Draft service manual", "manual",
                          "battery connector pinout", approved=False)
    ])
    assert not retriever.search("battery connector pinout")


def test_approved_manual_is_searchable_and_model_scoped():
    retriever = KnowledgeRetriever([
        KnowledgeDocument("m13-manual", "Galaxy M13 service manual", "manual",
                          "Galaxy M13 charging port inspection and USB connector checks.",
                          approved=True, manufacturer="Samsung", model="SM-M135FU",
                          version="rev A", reference="OEM service manual, rev A")
    ])
    assert not retriever.search("charging port")
    assert not retriever.search("charging port", manufacturer="Samsung", model="SM-A145F")
    result = retriever.search("charging port USB", manufacturer="Samsung", model="SM-M135FU")
    assert result[0]["source_id"] == "m13-manual"
    assert result[0]["model"] == "SM-M135FU"
    assert result[0]["reference"] == "OEM service manual, rev A"


def test_rejects_unknown_source_types_and_bounds_result_count():
    retriever = KnowledgeRetriever()
    with pytest.raises(ValueError, match="Unsupported"):
        retriever.add(KnowledgeDocument("x", "x", "web_scrape", "content", True))
    assert len(retriever.search("ADB", limit=999)) <= 5


def test_empty_and_noise_queries_return_no_results():
    retriever = KnowledgeRetriever()
    assert retriever.search("the and or") == []
    assert retriever.search("") == []


def test_penrose_assistant_includes_retrieved_sources_in_analysis():
    from app.services.intelligence.service import PenroseIntelligence

    assistant = PenroseIntelligence()
    result = assistant.chat(message="Why does ADB show unauthorized?")
    references = result["analysis"]["knowledge_references"]
    assert references
    assert references[0]["source_id"] == "adb-unauthorized"
    assert result["execution"] == "analysis_only"
