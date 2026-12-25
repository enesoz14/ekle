from pathlib import Path

import pytest
from pydantic import ValidationError

from src.models.schemas import (
    ClientDocument,
    ConsistencyIssue,
    ConsistencyIssueType,
    DocumentSegment,
    ExportConfig,
    ExportMode,
    ExportPlan,
    ExportPlanItem,
    FileType,
    MatchingReport,
    MatchResult,
    MatchStatus,
    PageVariant,
    PetitionAnalysis,
    PetitionAnnex,
    stamp_label,
)


@pytest.mark.parametrize(
    "n,no,total,variant,expected",
    [
        (3, 1, 1, PageVariant.SINGLE, "EK-3"),
        (3, 2, 3, PageVariant.SINGLE, "EK-3 Belge No. 2"),
        (1, 1, 1, PageVariant.TRANSLATION, "EK-1 TR"),
        (1, 1, 1, PageVariant.ORIGINAL, "EK-1 Orijinal"),
        (1, 2, 2, PageVariant.TRANSLATION, "EK-1 Belge No. 2 TR"),
        (1, 2, 2, PageVariant.ORIGINAL, "EK-1 Belge No. 2 Orijinal"),
    ],
)
def test_stamp_label(n, no, total, variant, expected):
    assert stamp_label(n, no, total, variant) == expected


def _item(no, variant, total=2):
    return ExportPlanItem(
        annex_number=1, annex_title="Faturalar", doc_no=no, docs_in_annex=total,
        variant=variant, source_pdf=Path("x.pdf"), page_start=0, page_end=0,
    )


def test_export_plan_translation_must_precede_original():
    ok = ExportPlan(items=[
        _item(1, PageVariant.TRANSLATION), _item(1, PageVariant.ORIGINAL),
        _item(2, PageVariant.TRANSLATION), _item(2, PageVariant.ORIGINAL),
    ])
    assert [i.stamp_text for i in ok.items] == [
        "EK-1 Belge No. 1 TR", "EK-1 Belge No. 1 Orijinal",
        "EK-1 Belge No. 2 TR", "EK-1 Belge No. 2 Orijinal",
    ]
    with pytest.raises(ValidationError):
        ExportPlan(items=[_item(1, PageVariant.TRANSLATION), _item(2, PageVariant.ORIGINAL)])
    with pytest.raises(ValidationError):
        ExportPlan(items=[_item(1, PageVariant.ORIGINAL), _item(1, PageVariant.TRANSLATION)])


def test_segment_and_document_bounds():
    doc = ClientDocument(original_name="a.pdf", path=Path("a.pdf"), file_type=FileType.PDF,
                         sha256="0", size_bytes=1, page_count=6)
    seg = DocumentSegment(document_id=doc.id, page_start=0, page_end=2, doc_type="Sözleşme", is_virtual=True)
    assert seg.page_count == 3 and seg.display_range() == "Sayfa 1-3"
    doc.segments = [seg, DocumentSegment(document_id=doc.id, page_start=3, page_end=3, language="en")]
    assert doc.is_compound and doc.segments[1].needs_translation
    with pytest.raises(ValidationError):
        DocumentSegment(document_id="x", page_start=3, page_end=1)
    with pytest.raises(ValidationError):
        doc.segments = [DocumentSegment(document_id=doc.id, page_start=0, page_end=6)]


def test_export_config():
    cfg = ExportConfig(output_dir=Path("out"), mode=ExportMode.BOTH)
    assert cfg.compress and cfg.wants_merged and cfg.wants_separate
    assert cfg.stamp_rgb == (200, 0, 0) and cfg.page_scale == 0.93
    with pytest.raises(ValidationError):
        ExportConfig(output_dir=Path("out"), page_scale=0.9)


def test_petition_and_matching_roundtrip():
    analysis = PetitionAnalysis(
        source_path=Path("d.docx"), file_type=FileType.DOCX, full_text="...",
        annexes=[PetitionAnnex(annex_number=1, title="Kira Sözleşmesi")],
        issues=[ConsistencyIssue(type=ConsistencyIssueType.SKIPPED_NUMBER, annex_numbers=[2], message="EK-2 atlanmış")],
    )
    assert analysis.annexes[0].label == "EK-1" and analysis.needs_numbering_confirmation
    assert PetitionAnalysis.model_validate_json(analysis.model_dump_json()) == analysis

    rep = MatchingReport(matches=[
        MatchResult(annex_number=1, document_id="b", confidence=70, rationale="r", order_in_annex=2),
        MatchResult(annex_number=1, document_id="a", confidence=90, rationale="r", order_in_annex=1),
        MatchResult(annex_number=1, document_id="c", confidence=40, rationale="r", status=MatchStatus.USER_REJECTED),
    ])
    assert [m.document_id for m in rep.for_annex(1)] == ["a", "b"]
    with pytest.raises(ValidationError):
        MatchResult(annex_number=1, document_id="a", confidence=120, rationale="r")
