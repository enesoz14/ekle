"""K25: aynı dosyanın bitişik, başlıksız (türsüz) artık parçaları eşleşen parçanın ekine
devam parçası olarak katılır; farklı türlü ya da başka eke uyan parça katılmaz. YAPAY kurgu."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import ClientDocument, DocumentSegment, FileType, PageText, PetitionAnnex
from tests.test_matcher import mk_analysis


@pytest.fixture(autouse=True)
def ollama_yok(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")


def _belge(ad: str, parcalar: list[tuple[str, str, str]]) -> ClientDocument:
    """parcalar: [(tür, başlık, metin)]; her parça tek sayfa."""
    d = ClientDocument(path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="0", size_bytes=1,
                       page_count=len(parcalar),
                       pages=[PageText(page_index=i, text=t) for i, (_, _, t) in enumerate(parcalar)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=ad, page_start=i, page_end=i, doc_type=dt,
                                  title=bs) for i, (dt, bs, _) in enumerate(parcalar)]
    return d


KIRA = ("Sözleşme", "KİRA SÖZLEŞMESİ", "KİRA SÖZLEŞMESİ\nKiraya veren Ali, kiracı Veli. Tarih 01.03.2024. Aylık kira 85.000 TL.")
DEVAM = ("", "", "maddeler devam eder. taraflar işbu hususlarda mutabıktır.")
DEKONT = ("Dekont", "DEKONT", "DEKONT\nGönderen Veli, alıcı Ali. 14.04.2024 tarihli havale.")


def _esle(*ekler, belgeler):
    return mt.match_annexes(mk_analysis(*ekler), belgeler, use_llm=False)


def test_tursuz_bitisik_parca_devam_olarak_katilir():
    ek = PetitionAnnex(annex_number=1, title="Kira Sözleşmesi", expected_dates=[date(2024, 3, 1)],
                       expected_amounts=["85.000 TL"])
    d = _belge("a.pdf", [KIRA, DEVAM, DEVAM])
    rep = _esle(ek, belgeler=[d])
    assert not rep.unmatched_documents, rep.unmatched_documents
    sayfalar = sorted(sum(((m.segment_id and next(s for s in d.segments if s.id == m.segment_id).page_start,)
                           and [next(s for s in d.segments if s.id == m.segment_id).page_start]
                           for m in rep.for_annex(1)), []))
    assert sayfalar == [0, 1, 2]
    ana = [m for m in rep.for_annex(1) if m.part_of is None]
    assert len(ana) == 1
    # devam parçaları ana belgenin numarasını paylaşır ve "Kesin" gösterilmez
    for m in rep.for_annex(1):
        if m.part_of:
            assert m.confidence < 75


def test_farkli_turlu_parca_katilmaz():
    ek = PetitionAnnex(annex_number=1, title="Kira Sözleşmesi", expected_dates=[date(2024, 3, 1)],
                       expected_amounts=["85.000 TL"])
    d = _belge("a.pdf", [KIRA, DEKONT])
    rep = _esle(ek, belgeler=[d])
    assert len(rep.for_annex(1)) == 1
    assert len(rep.unmatched_documents) == 1


def test_baska_eke_uyan_parca_katilmaz():
    ek1 = PetitionAnnex(annex_number=1, title="Kira Sözleşmesi", expected_dates=[date(2024, 3, 1)],
                        expected_amounts=["85.000 TL"])
    ek2 = PetitionAnnex(annex_number=2, title="Dekont", expected_dates=[date(2024, 4, 14)])
    d = _belge("a.pdf", [KIRA, ("", "", "havale dekontu 14.04.2024 tarihli ödeme Veli Ali")])
    rep = _esle(ek1, ek2, belgeler=[d])
    # ikinci sayfa EK-2'ye uyuyor: EK-1'in devamı olarak alınmaz
    assert all(m.annex_number != 1 or m.part_of is None for m in rep.matches)
