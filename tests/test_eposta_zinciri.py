"""E-posta yazışma zinciri.

Yapay .eml dosyaları: aynı konulu RE:/FW: zinciri (3 e-posta) + farklı konulu 1 e-posta.
* çoğul atıf ("yazışma kayıtları") zinciri ekler,
* tekil atıf ("bir e-posta mesajında") yalnız tek e-postayı ekler,
* yapay zekânın belirsiz seçimi zinciri genişletmez.
Ollama mock'lanır; gerçek veri yok.
"""

from __future__ import annotations

import random
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.ai_local.document_splitter import segment_all
from src.models.schemas import AnnexReference, PetitionAnnex, ReferenceKind
from src.parsers.client_folder_indexer import index_client_folder
from tests.test_matcher import mk_analysis

KONU = "Sevkiyat gecikmesi hakkında"
EPOSTALAR = [
    ("01_ilk.eml", KONU, "Konteyner liman gecikmesi nedeniyle teslim edilemedi.",
     "Mon, 03 Mar 2025 10:00:00 +0300"),
    ("02_cevap.eml", f"RE: {KONU}", "Gecikme için özür dileriz, yeni tarih bildirilecek.",
     "Tue, 04 Mar 2025 10:00:00 +0300"),
    ("03_ilet.eml", f"FW: RE: {KONU}", "Yönetime iletilmiştir.", "Wed, 05 Mar 2025 10:00:00 +0300"),
    ("04_baska.eml", "Fatura ödeme talebi", "Faturanın ödenmesini rica ederiz. Tutar 5.000 TL.",
     "Mon, 10 Mar 2025 10:00:00 +0300"),
]


@pytest.fixture(autouse=True)
def ollama_yok(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")


def _klasor(kok: Path, eposta=EPOSTALAR):
    klasor = kok / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    for ad, konu, govde, tarih in eposta:
        m = EmailMessage()
        m["Subject"], m["From"], m["To"], m["Date"] = konu, "ali@ornek.test", "veli@ornek.test", tarih
        m.set_content(govde)
        (klasor / ad).write_bytes(bytes(m))
    docs = index_client_folder(klasor, kok / "calisma")
    segment_all(docs, use_llm=False)
    return docs


def _ek(baslik: str, baglam: str, tarih: date | None = date(2025, 3, 3)) -> PetitionAnnex:
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text="EK-1", annex_number=1,
                         paragraph_index=0, char_start=0, char_end=4, context=baglam)
    return PetitionAnnex(annex_number=1, title=baslik, references=[ref],
                         expected_dates=[tarih] if tarih else [],
                         evidence_subject="sevkiyat gecikmesi")


def _esle(docs, ek):
    rep = mt.match_annexes(mk_analysis(ek), docs, use_llm=True)
    ad = {d.id: d.original_name for d in docs}
    return rep, sorted(ad[m.document_id] for m in rep.matches)


COGUL = _ek("Sevkiyat gecikmesi yazışma kayıtları",
            "Taraflar arasındaki sevkiyat gecikmesine ilişkin yazışma kayıtları (EK-1)")
TEKIL = _ek("Sevkiyat gecikmesi e-posta",
            "Davalıya gönderilen 03.03.2025 tarihli bir e-posta mesajında sevkiyat gecikmesi "
            "bildirilmiştir (EK-1)")


def test_cogul_atif_zinciri_ekler(tmp_path: Path) -> None:
    docs = _klasor(tmp_path)
    rep, adlar = _esle(docs, COGUL)
    assert adlar == ["01_ilk.eml", "02_cevap.eml", "03_ilet.eml"], adlar
    assert "04_baska.eml" in {u.filename for u in rep.unmatched_documents}
    zincir = [m for m in rep.matches
              if any(e.field == "e-posta_zinciri" for e in m.evidence)]
    assert {next(d.original_name for d in docs if d.id == m.document_id) for m in zincir} == {
        "02_cevap.eml", "03_ilet.eml"}
    assert all("Aynı e-posta yazışmasının parçası" in m.rationale for m in zincir)
    assert [m.order_in_annex for m in rep.matches] == [1, 2, 3]


def test_tekil_atif_yalniz_tek_eposta(tmp_path: Path) -> None:
    docs = _klasor(tmp_path)
    rep, adlar = _esle(docs, TEKIL)
    assert adlar == ["01_ilk.eml"], f"tekil atıf zinciri de ekledi: {adlar}"
    assert {u.filename for u in rep.unmatched_documents} == {"02_cevap.eml", "03_ilet.eml",
                                                              "04_baska.eml"}
    assert not any(e.field == "e-posta_zinciri" for m in rep.matches for e in m.evidence)


@pytest.mark.parametrize("baslik,baglam", [
    ("Sevkiyat gecikmesi e-postaları", "Taraflar arasında gönderilen sevkiyat gecikmesi e-postaları (EK-1)"),
    ("Sevkiyat gecikmesi yazışmaları", "Davalı ile yapılan sevkiyat gecikmesi yazışmaları (EK-1)"),
    ("Sevkiyat gecikmesi mailleri", "Sevkiyat gecikmesine ilişkin mailler (EK-1)"),
])
def test_cogul_ipuclari_zinciri_acar(tmp_path: Path, baslik: str, baglam: str) -> None:
    docs = _klasor(tmp_path)
    _, adlar = _esle(docs, _ek(baslik, baglam))
    assert {"01_ilk.eml", "02_cevap.eml", "03_ilet.eml"} <= set(adlar), adlar
    assert "04_baska.eml" not in adlar, "farklı konulu e-posta zincire karıştı"


def test_farkli_konulu_eposta_zincire_girmez(tmp_path: Path) -> None:
    docs = _klasor(tmp_path)
    _, adlar = _esle(docs, COGUL)
    assert "04_baska.eml" not in adlar


def test_belge_sirasi_sonucu_degistirmez(tmp_path: Path) -> None:
    """Klasör listesi karıştırılsa da (5 deneme) zincir aynı üç e-postayı ekler."""
    docs = _klasor(tmp_path)
    kume = set()
    rnd = random.Random(7)
    for _ in range(5):
        karisik = docs[:]
        rnd.shuffle(karisik)
        _, adlar = _esle(karisik, COGUL)
        kume.add(tuple(adlar))
    assert kume == {("01_ilk.eml", "02_cevap.eml", "03_ilet.eml")}


def test_ek_noktalamasi_konu_oneklerini_yok_sayar(tmp_path: Path) -> None:
    """YNT:/ILT:/RE[2]: önekleri de aynı zincir sayılır."""
    eposta = [
        ("a.eml", "Teslimat sorunu bildirimi", "Konteyner liman teslimat sorunu.",
         "Mon, 03 Mar 2025 10:00:00 +0300"),
        ("b.eml", "YNT: Teslimat sorunu bildirimi", "Yanıt verilmiştir teslimat sorunu.",
         "Tue, 04 Mar 2025 10:00:00 +0300"),
        ("c.eml", "ILT: YNT: Teslimat sorunu bildirimi", "İletildi teslimat sorunu.",
         "Wed, 05 Mar 2025 10:00:00 +0300"),
    ]
    docs = _klasor(tmp_path, eposta)
    ek = _ek("Teslimat sorunu yazışma kayıtları",
             "Taraflar arasındaki teslimat sorunu yazışma kayıtları (EK-1)")
    ek.evidence_subject = "teslimat sorunu"
    _, adlar = _esle(docs, ek)
    assert adlar == ["a.eml", "b.eml", "c.eml"], adlar


# ----------------------------------------------- belirsiz yapay zekâ seçimi (mock)
def _llm_sec(monkeypatch, secim: int, guven: float):
    sorular: list[str] = []

    def uret(prompt, **kw):
        if "ADAYLAR:" not in prompt:
            return {"match": False, "confidence": 40}
        sorular.append(prompt)
        return {"choice": secim, "confidence": guven}

    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "generate_json", uret)
    monkeypatch.setattr(ollama_client, "embed",
                        lambda *a, **k: (_ for _ in ()).throw(ollama_client.OllamaUnavailableError("x")))
    return sorular


@pytest.mark.parametrize("secim", [0, 1, 2])
def test_belirsiz_yz_secimi_zinciri_genisletmez(tmp_path: Path, monkeypatch, secim) -> None:
    """Kural kanıtı olmayan ek (bilgisiz atıf): model zincirdeki bir e-postayı seçse bile
    yalnız o e-posta atanır; zincirin diğer e-postaları yayılmaz."""
    docs = _klasor(tmp_path)
    bilgisiz = _ek("Yazışma Kayıtları",
                   "Taraflar arasındaki sevkiyat gecikmesine ilişkin yazışma kayıtları (EK-1)",
                   tarih=None)
    bilgisiz.evidence_subject = ""
    sorular = _llm_sec(monkeypatch, secim, 90)
    rep, adlar = _esle(docs, bilgisiz)
    assert sorular, "senaryo modele sorulmadı; test belirsiz seçimi sınamıyor"
    assert len(adlar) <= 1, f"belirsiz seçim zinciri genişletti: {adlar}"
    assert not any(e.field == "e-posta_zinciri" for m in rep.matches for e in m.evidence)
    for m in rep.matches:
        assert m.confidence < 75      # "Kontrol edin"


def test_dusuk_guvenli_secim_hicbir_sey_atamaz(tmp_path: Path, monkeypatch) -> None:
    docs = _klasor(tmp_path)
    bilgisiz = _ek("Yazışma Kayıtları",
                   "Taraflar arasındaki sevkiyat gecikmesine ilişkin yazışma kayıtları (EK-1)",
                   tarih=None)
    bilgisiz.evidence_subject = ""
    sorular = _llm_sec(monkeypatch, 0, 60)
    rep, adlar = _esle(docs, bilgisiz)
    assert sorular and adlar == []
