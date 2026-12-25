"""Başlık 3.2 — `CaseSessionState` şeması (E1).

Yalnız yapay veriler: elle kurulmuş PetitionAnalysis / ClientDocument / MatchingReport.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from src.models.schemas import (
    AnnexReference,
    CaseSessionState,
    ClientDocument,
    DecisionOutcome,
    DocumentSegment,
    ExternalDecision,
    ExternalDecisionKind,
    ExportMode,
    FileType,
    MatchEvidence,
    MatchingReport,
    MatchResult,
    MatchStatus,
    PageText,
    PetitionAnalysis,
    PetitionAnnex,
    ReferenceKind,
    SessionStage,
    TranslationResult,
    UnmatchedDocument,
)


# --------------------------------------------------------------------------- #
# Yapay veri kurucuları
# --------------------------------------------------------------------------- #


def _analiz() -> PetitionAnalysis:
    ek1 = PetitionAnnex(
        annex_number=1,
        title="Kira Sözleşmesi",
        evidence_subject="Sözleşme ilişkisi",
        expected_dates=[date(2023, 4, 12)],
        expected_amounts=["15.000 USD"],
        references=[
            AnnexReference(
                kind=ReferenceKind.INLINE_TAG,
                raw_text="(EK-1)",
                annex_number=1,
                paragraph_index=2,
                char_start=10,
                char_end=16,
            )
        ],
        in_evidence_list=True,
    )
    ek2 = PetitionAnnex(annex_number=2, title="Ödeme Dekontu", evidence_subject="Ödeme")
    return PetitionAnalysis(
        source_path=Path("C:/yapay/dilekce.docx"),
        file_type=FileType.DOCX,
        full_text="Yapay dilekçe metni.",
        paragraphs=["Yapay dilekçe metni."],
        annexes=[ek1, ek2],
    )


def _belge() -> ClientDocument:
    belge = ClientDocument(
        path=Path("C:/yapay/klasor/belge.pdf"),
        original_name="belge.pdf",
        file_type=FileType.PDF,
        sha256="a" * 64,
        size_bytes=1234,
        page_count=4,
        pages=[PageText(page_index=i, text=f"sayfa {i}") for i in range(4)],
    )
    belge.segments = [
        DocumentSegment(document_id=belge.id, page_start=0, page_end=1, doc_type="Sözleşme", title="Kira"),
        DocumentSegment(document_id=belge.id, page_start=2, page_end=3, doc_type="Dekont", title="Ödeme"),
    ]
    return belge


def _rapor(belge: ClientDocument) -> MatchingReport:
    parca_ids = [s.id for s in belge.segments]
    m1 = MatchResult(
        annex_number=1,
        document_id=belge.id,
        segment_id=parca_ids[0],
        confidence=88.0,
        rationale="Tarih eşleşti",
        evidence=[MatchEvidence(field="tarih", value="12.04.2023", weight=40.0)],
        status=MatchStatus.AUTO,
    )
    m2 = MatchResult(
        annex_number=2,
        document_id=belge.id,
        segment_id=parca_ids[1],
        confidence=72.5,
        rationale="Tutar eşleşti",
        status=MatchStatus.USER_CONFIRMED,
        order_in_annex=1,
        translate=True,
    )
    return MatchingReport(
        matches=[m1, m2],
        unmatched_documents=[
            UnmatchedDocument(
                document_id=belge.id,
                segment_id=None,
                filename="belge.pdf",
                best_candidate_annex=2,
                best_candidate_score=41.0,
            )
        ],
        unmatched_annexes=[],
        threshold=60.0,
    )


# --------------------------------------------------------------------------- #
# Testler
# --------------------------------------------------------------------------- #


def test_varsayilanlar():
    durum = CaseSessionState()
    assert durum.schema_version == 1
    assert durum.stage is SessionStage.NEW
    assert durum.threshold == 60.0
    assert durum.export_mode is ExportMode.SINGLE_MERGED
    assert durum.use_llm is True and durum.ocr is True
    assert durum.documents == [] and durum.translations == {}
    assert durum.include_foreign == []
    assert durum.saved_at is None


def test_bos_durum_json_gidis_donus():
    durum = CaseSessionState()
    geri = CaseSessionState.model_validate_json(durum.model_dump_json())
    assert geri.model_dump() == durum.model_dump()
    assert geri.stage is SessionStage.NEW


def test_dolu_durum_gidis_donus():
    analiz = _analiz()
    belge = _belge()
    rapor = _rapor(belge)
    durum = CaseSessionState(
        app_version="2.0.0",
        saved_at=datetime(2026, 10, 29, 12, 30),
        stage=SessionStage.MATCHED,
        petition_path=Path("C:/yapay/dilekçe ĞÜŞİ.docx"),
        client_folder=Path("C:/yapay/klasör"),
        output_dir=Path("C:/yapay/çıktı"),
        threshold=75.0,
        export_mode=ExportMode.SEPARATE_FOLDER,
        original_analysis=analiz,
        analysis=analiz,
        base_petition=Path("C:/yapay/dilekce.docx"),
        current_petition=Path("C:/yapay/dilekce_duzeltilmis.docx"),
        apply_fix=True,
        add_table=False,
        added_annex_numbers=[3, 4],
        include_foreign=[(16, 2), (7, 1)],
        documents=[belge],
        matching=rapor,
        translations={
            rapor.matches[1].id: TranslationResult(
                document_id=belge.id,
                segment_id=rapor.matches[1].segment_id,
                source_language="en",
                translated_text="Yapay çeviri metni",
                pdf_path=Path("C:/yapay/ceviri.pdf"),
            )
        },
        custom_segment_ids=[belge.segments[0].id],
        remainder_segment_ids=[belge.segments[1].id],
        unsupported_files=[Path("C:/yapay/klasor/bozuk.xyz")],
    )
    assert len(durum.analysis.annexes) == 2
    json_metni = durum.model_dump_json(indent=1)
    geri = CaseSessionState.model_validate_json(json_metni)
    assert geri.model_dump() == durum.model_dump()
    assert geri.stage is SessionStage.MATCHED
    assert len(geri.matching.matches) == 2
    assert len(geri.matching.unmatched_documents) == 1
    assert geri.matching.matches[0].evidence[0].field == "tarih"
    assert geri.documents[0].segments[0].title == "Kira"
    assert geri.saved_at == datetime(2026, 10, 29, 12, 30)


def test_include_foreign_tuple_olarak_doner():
    durum = CaseSessionState(include_foreign=[[16, 2], [7, 1]])  # JSON'dan liste gelir
    assert durum.include_foreign == [(16, 2), (7, 1)]
    assert all(isinstance(k, tuple) for k in durum.include_foreign)
    geri = CaseSessionState.model_validate_json(durum.model_dump_json())
    assert geri.include_foreign == [(16, 2), (7, 1)]


def test_gecersiz_esik_reddedilir():
    with pytest.raises(Exception):
        CaseSessionState(threshold=150)
    with pytest.raises(Exception):
        CaseSessionState(threshold=-1)


def test_gecersiz_asama_reddedilir():
    with pytest.raises(Exception):
        CaseSessionState(stage="bilinmeyen")


# --------------------------------------------------------------------------- #
# E11 — Dış karar modelleri
# --------------------------------------------------------------------------- #


def test_disar_karar_varsayilanlari():
    karar = ExternalDecision(kind=ExternalDecisionKind.ASSIGN, rationale="Ek-1'e kira sözleşmesi")
    assert karar.kind is ExternalDecisionKind.ASSIGN
    assert karar.annex_number is None and karar.match_id is None and karar.document_id is None
    assert karar.value is None and karar.page_range is None
    assert karar.title == "" and karar.subject == ""
    assert karar.foreign_keys == []
    assert karar.confidence == 50.0
    assert karar.source == "external"
    # Metin olarak da kabul edilir (MCP'den JSON gelir).
    assert ExternalDecision(kind="add_table", rationale="x").kind is ExternalDecisionKind.ADD_TABLE


def test_disar_karar_bos_gerekce_reddedilir():
    with pytest.raises(Exception):
        ExternalDecision(kind="unassign", rationale="")
    with pytest.raises(Exception):
        ExternalDecision(kind="unassign", rationale="a" * 1001)
    # Sınırda kabul.
    assert len(ExternalDecision(kind="unassign", rationale="a" * 1000).rationale) == 1000


def test_disar_karar_bilinmeyen_tur_reddedilir():
    for gecersiz in ("split", "stamp", "delete", ""):
        with pytest.raises(Exception):
            ExternalDecision(kind=gecersiz, rationale="gerekçe")


def test_disar_karar_confidence_siniri():
    for gecersiz in (-1, 101):
        with pytest.raises(Exception):
            ExternalDecision(kind="set_translate", rationale="x", confidence=gecersiz)
    assert ExternalDecision(kind="set_translate", rationale="x", confidence=100).confidence == 100
    assert ExternalDecision(kind="set_translate", rationale="x", confidence=0).confidence == 0


def test_karar_sonucu_dogrulama():
    sonuc = DecisionOutcome(index=0, kind="assign", ok=True, message="Eklendi", annex_number=2)
    assert sonuc.match_id is None and sonuc.annex_number == 2
    with pytest.raises(Exception):
        DecisionOutcome(index=-1, kind="assign", ok=False, message="x")
    with pytest.raises(Exception):
        DecisionOutcome(index=0, kind="bilinmeyen", ok=False, message="x")


def test_decision_log_gidis_donus():
    durum = CaseSessionState(
        stage=SessionStage.MATCHED,
        decision_log=[
            ExternalDecision(
                kind="assign", annex_number=2, document_id="d1", rationale="Elle atama",
                page_range=(1, 2), confidence=90.0, source="mcp",
            ),
            ExternalDecision(kind="foreign_answer", foreign_keys=[(16, 2), (7, 1)], rationale="Cevap"),
            ExternalDecision(kind="add_table", value=True, rationale="Tablo istendi"),
        ],
    )
    assert len(durum.decision_log) == 3
    geri = CaseSessionState.model_validate_json(durum.model_dump_json())
    assert geri.model_dump() == durum.model_dump()
    assert [k.kind for k in geri.decision_log] == [
        ExternalDecisionKind.ASSIGN,
        ExternalDecisionKind.FOREIGN_ANSWER,
        ExternalDecisionKind.ADD_TABLE,
    ]
    assert geri.decision_log[0].page_range == (1, 2)
    assert geri.decision_log[1].foreign_keys == [(16, 2), (7, 1)]
    assert geri.decision_log[2].value is True
