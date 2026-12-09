from pathlib import Path

UI_INDEX = Path(__file__).resolve().parents[1] / "app" / "api" / "static" / "index.html"


def test_qa_create_review_requires_a_valid_record_id():
    html = UI_INDEX.read_text(encoding="utf-8")
    assert 'id="qa-create-review" class="secondary" disabled' in html
    assert 'id="qa-record-help"' in html
    assert 'if (!/^[1-9]\\d*$/.test(raw)) return null;' in html
    assert 'Number.isSafeInteger(value)' in html
    assert 'qaUpdateCreateReviewState("Enter a valid positive repair record ID or select a QA queue row.")' in html


def test_qa_queue_selection_populates_record_and_highlights_row():
    html = UI_INDEX.read_text(encoding="utf-8")
    assert 'tr.dataset.recordId = String(rows[index].repair_record_id);' in html
    assert 'tr.dataset.reviewId = rows[index].qa_review_id ? String(rows[index].qa_review_id) : "";' in html
    assert 'tr.classList.add("selected");' in html
    assert 'state.quality.selectedRecordId = Number(tr.dataset.recordId);' in html
    assert '$("#qa-record-id").value = tr.dataset.recordId;' in html
    assert '$("#qa-record-id").addEventListener("input"' in html


def test_qa_queue_without_existing_review_does_not_load_record_as_review_id():
    html = UI_INDEX.read_text(encoding="utf-8")
    assert 'if (tr.dataset.reviewId) {' in html
    assert 'loadQAReview(tr.dataset.reviewId).catch(showError);' in html
    assert 'No QA review exists for this repair record yet.' in html
