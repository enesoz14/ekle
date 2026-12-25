"""K25: yerel model hakemi kuralsız yoldan KÖTÜ sonuç vermesin.
* İki bağımsız kural kanıtı (tam tür + başlık sözcükleri) olan adayı model tek başına reddedemez.
* Modelin "evet"i, kural tabanlı kanıt (gömme dışı) yoksa adayı eşiğin üstüne çıkarmaz.
Ollama sahte; YAPAY kurgular (gerçek içerik yok)."""
from __future__ import annotations

from datetime import date

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import MatchEvidence, PetitionAnnex
from tests.test_matcher import mk_analysis, mk_doc


class SahteHakem:
    def __init__(self, match: bool, conf: float) -> None:
        self.match, self.conf, self.cagri = match, conf, 0

    def generate_json(self, prompt: str, **kw):
        if "ADAYLAR:" in prompt:
            return {"choice": -1, "confidence": 0}
        self.cagri += 1
        return {"match": self.match, "confidence": self.conf}


@pytest.fixture
def hakem(monkeypatch):
    def kur(match: bool, conf: float) -> SahteHakem:
        h = SahteHakem(match, conf)
        monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
        monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
        monkeypatch.setattr(ollama_client, "generate_json", h.generate_json)
        monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
            ollama_client.OllamaUnavailableError("gömme yok")))
        return h
    return kur


def _sc(*kanit: tuple[str, float]) -> mt._Score:
    s = mt._Score()
    s.evidence = [MatchEvidence(field=f, value="x", weight=w) for f, w in kanit]
    return s


def test_yardimcilar():
    assert mt._independent_rule_evidence(_sc(("belge_türü", mt.W_TYPE), ("başlık_sözcükleri", 12.0)))
    assert not mt._independent_rule_evidence(_sc(("belge_türü", mt.W_TYPE), ("başlık_sözcükleri", 5.0)))
    assert not mt._independent_rule_evidence(_sc(("yaygın_tür", mt.W_TYPE / 2), ("başlık_sözcükleri", 15.0)))
    assert mt._rule_weight(_sc(("başlık_sözcükleri", 5.0), ("anlamsal_benzerlik", 9.0))) == 5.0
    assert mt._rule_weight(_sc(("belge_türü", 35.0), ("anlamsal_en_yakın", 12.0))) == 35.0


def test_model_iki_bagimsiz_kanitli_adayi_reddedemez(hakem):
    h = hakem(False, 85.0)
    # ekin tarihi belgede yok: puan eşik civarına iner; tür + başlık sözcükleri tutuyor
    ek = PetitionAnnex(annex_number=1, title="İhtarname hasar ihbarı sigorta şirketi",
                       expected_dates=[date(2026, 2, 28)])
    d = mk_doc("a.pdf", "İHTARNAME", "İHTARNAME sigorta şirketi hasar ihbarı hakkında 03.01.2026", "İhtarname")
    rep = mt.match_annexes(mk_analysis(ek), [d], use_llm=True)
    assert h.cagri >= 1, "kurgu hakem bandına girmedi"
    assert len(rep.matches) == 1, [(m.confidence, m.rationale) for m in rep.matches]


def test_model_evet_kural_kaniti_yoksa_esigi_asmaz(hakem):
    h = hakem(True, 95.0)
    # ekin başlığından yalnız bir sözcük belgede var: puan %50 (hakem bandı), kural kanıtı 7,5 puan
    ek = PetitionAnnex(annex_number=1, title="Sigorta bilgilendirme")
    d = mk_doc("a.pdf", "Yazı", "Genel yazı: sigorta konusunda kısa not", "")
    rep = mt.match_annexes(mk_analysis(ek), [d], use_llm=True)
    assert h.cagri >= 1, "kurgu hakem bandına girmedi"
    assert not rep.matches, [(m.confidence, m.rationale) for m in rep.matches]


def _cok_sayfali(ad: str, sayfa: int, metin: str):
    from pathlib import Path

    from src.models.schemas import ClientDocument, DocumentSegment, FileType, PageText
    d = ClientDocument(path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="0", size_bytes=1,
                       page_count=sayfa, pages=[PageText(page_index=i, text=metin) for i in range(sayfa)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=ad, page_start=0, page_end=sayfa - 1, doc_type="",
                                  title="")]
    return d


def _bilgisiz_ek():
    from src.models.schemas import AnnexReference, ReferenceKind
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text="EK-4", annex_number=4, paragraph_index=0,
                         char_start=6, char_end=10, context="Ödemelerde gecikme nedeniyle tahakkuk eden bedeller")
    return PetitionAnnex(annex_number=4, title="Ek-4", references=[ref])


@pytest.mark.parametrize("sayfa,atanir", [(2, True), (7, False)])
def test_kanitsiz_buyuk_aday_modelin_secimiyle_atanmaz(monkeypatch, sayfa, atanir):
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
    # yalnız anlamsal benzerlik (zayıf kanıt): ek vektörü [1,0], belge vektörü cos=0,52
    monkeypatch.setattr(ollama_client, "embed",
                        lambda texts, *a, **k: [[1.0, 0.0]] + [[0.52, 0.854]] * (len(texts) - 1))
    monkeypatch.setattr(ollama_client, "generate_json",
                        lambda prompt, **kw: {"choice": 0, "confidence": 92} if "ADAYLAR:" in prompt
                        else {"match": False, "confidence": 50})
    d = _cok_sayfali("a.pdf", sayfa, "bedeller hakkında genel liste")
    rep = mt.match_annexes(mk_analysis(_bilgisiz_ek()), [d], use_llm=True)
    assert bool(rep.matches) is atanir, [(m.confidence, m.rationale) for m in rep.matches]
