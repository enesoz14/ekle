"""Benzerlik ölçümü yokken (Ollama kapalı) aynı türden belgeler tek bir eke toplu doldurulmaz (24.12.2026).

Dilekçede birden çok fatura eki varken "türü fatura" ve dosya adındaki "fatura" sözcüğü aynı bilgidir; hangi ekin
faturası olduğunu söylemez. Bu belgeler açıkta kalır. Dilekçede tek fatura eki varsa davranış değişmez. Yapay veri."""
from __future__ import annotations

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import PetitionAnnex
from tests.test_matcher import mk_analysis, mk_doc


@pytest.fixture(autouse=True)
def _ollama_kapali(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)


def _faturalar(n: int = 6, ek_metin: str = ""):
    return [mk_doc(f"fatura_{i:03d}.pdf", "FATURA", f"FATURA No {700 + i} muhtelif hizmet bedeli {ek_metin}", "Fatura")
            for i in range(n)]


def _ek(no: int, baslik: str) -> PetitionAnnex:
    return PetitionAnnex(annex_number=no, title=baslik)


UC_EK = [_ek(1, "Enkaz kaldırma çalışmalarına ait faturalar"), _ek(2, "Vinç kiralama giderlerine ait faturalar"),
         _ek(3, "Avukatlık ücretine ait faturalar")]


def test_birden_cok_fatura_eki_varken_faturalar_tek_eke_dolmaz():
    rep = mt.match_annexes(mk_analysis(*UC_EK), _faturalar(), use_llm=False)
    assert rep.matches == [], [(m.annex_number, m.confidence) for m in rep.matches]
    assert len(rep.unmatched_documents) == 6


def test_butun_dosya_adlarinda_gecen_sozcuk_kanit_sayilmaz():
    """Klasördeki her dosyanın adında "sanayi" geçiyor; ek başlığındaki "sanayi" hangi fatura olduğunu söylemez."""
    ekler = [_ek(1, "Sanayi sitesindeki enkaz kaldırma giderlerine ait faturalar"), *UC_EK[1:]]
    belgeler = [mk_doc(f"sanayi_{i:03d}.pdf", "FATURA", f"FATURA No {700 + i} muhtelif hizmet bedeli", "Fatura")
                for i in range(8)]
    rep = mt.match_annexes(mk_analysis(*ekler), belgeler, use_llm=False)
    assert rep.matches == [], [(m.annex_number, m.confidence) for m in rep.matches]


def test_konusu_tutan_fatura_yine_eklenir():
    belgeler = _faturalar(5) + [mk_doc("fatura_900.pdf", "FATURA", "FATURA vinç kiralama giderlerine ait bedel", "Fatura")]
    rep = mt.match_annexes(mk_analysis(*UC_EK), belgeler, use_llm=False)
    assert [(m.annex_number, m.document_id) for m in rep.matches] == [(2, belgeler[-1].id)]


def test_tek_fatura_eki_varken_davranis_degismez():
    ekler = [_ek(1, "Enkaz kaldırma çalışmalarına ait faturalar"), _ek(2, "Vekaletname sureti")]
    rep = mt.match_annexes(mk_analysis(*ekler), _faturalar(4), use_llm=False)
    assert {m.annex_number for m in rep.matches} == {1}
    assert len(rep.matches) == 4
