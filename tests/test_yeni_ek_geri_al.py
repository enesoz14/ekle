"""KUSUR-36: "Yeni Ek Olarak Dahil Et" tek geri alma adımı yazar.

Eskiden `CaseSession.add_unmatched_as_annex` adım yazmıyordu: Geri Al bir önceki işlemi alıyor,
yeni ek (eşleşmesiz) hayalet olarak kalıyordu. Yapay veri, Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from tests._session_yardim import belge_pdf, dava_kur  # noqa: E402


def _oturum(tmp_path, fazla: int = 1) -> CaseSession:
    dilekce, klasor = dava_kur(tmp_path)
    for i in range(1, fazla + 1):
        belge_pdf(klasor / f"fazla_{i}.pdf", [f"FAZLA BELGE {i}", "Dilekçede geçmiyor.", f"Tarih: 0{i}.07.2026"])
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    return s


def test_yeni_ek_tek_adimda_geri_alinir(tmp_path):
    s = _oturum(tmp_path)
    e = s.engine
    u = e.matching.unmatched_documents[0]
    ek_sayisi = len(e.analysis.annexes)
    eslesme = len(e.matching.matches)
    derinlik = len(e._undo_stack)

    annex = s.add_unmatched_as_annex(u, "Yeni Ek")
    assert len(e._undo_stack) == derinlik + 1
    assert len(e.analysis.annexes) == ek_sayisi + 1

    s.undo()
    assert len(e._undo_stack) == derinlik
    assert len(e.analysis.annexes) == ek_sayisi          # hayalet ek kalmaz
    assert all(a.annex_number != annex.annex_number for a in e.analysis.annexes)
    assert len(e.matching.matches) == eslesme
    assert annex.annex_number not in e.added_annex_numbers
    assert any(x.document_id == u.document_id for x in e.matching.unmatched_documents)
