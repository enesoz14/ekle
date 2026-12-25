"""K12 gerileme testi: dosya adındaki "Ek-N" etiketi (YAPAY senaryo, kodla üretilmiş).

Kök neden: bir ekin başlık sözcükleri klasörün çoğunluğunda geçiyorsa (aynı ekin çok sayıda belgesi hep aynı özel
adları taşır) `_drop_common_tokens` bunları "yaygın" sayıp kanıttan çıkarıyordu; geriye hiçbir belgede geçmeyen
sözcükler kalınca ek 0 puan alıyordu. Dosya adındaki "Ek-5" / "Ek - 5" / "Ek -5" etiketi hiç kanıt sayılmıyordu.
Ollama kullanılmaz; gerçek müvekkil verisi YOKTUR.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import (
    ClientDocument,
    DocumentSegment,
    FileType,
    PageText,
    PetitionAnalysis,
    PetitionAnnex,
)


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)


def _doc(name, text):
    d = ClientDocument(path=Path(name), original_name=name, file_type=FileType.PDF, sha256=name, size_bytes=1,
                       page_count=1, pages=[PageText(page_index=0, text=text)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=name, page_start=0, page_end=0, doc_type="",
                                  title=text.splitlines()[0])]
    return d


def _analysis(*annexes):
    return PetitionAnalysis(source_path=Path("x.docx"), file_type=FileType.DOCX, full_text="", annexes=list(annexes))


GAZETE_BASLIK = ("Zorvan Mimarlık’ın Nehir Şirketi’ni münferit imza yetkisiyle yönettiğini gösteren "
                 "Sicil Gazetesi Sayfaları")
GAZETE_ADLAR = ["Ek - 5 12 Mart 2011 - 1.pdf", "Ek - 5 12 Mart 2011 - 2.pdf", "Ek -5 3 Mayıs 2012.pdf",
                "Ek-5 9 Nisan 2013 - 1.pdf", "Ek-5 9 Nisan 2013 - 2.pdf", "EK 5 1 Eylül 2014.pdf",
                "ek5_2015_a.pdf", "Ek - 5 2016.pdf"]


def _gazete_sayfasi(i):
    # Sayfalar aynı özel adları (Zorvan, Nehir, imza, sicil, gazete ...) taşır; başlıktaki "yönettiğini" ve
    # "sayfaları" sözcükleri sayfalarda geçmez (gerçek senaryodaki gibi).
    return (f"SAYFA : {300 + i}\nZorvan Mimarlık Nehir Şirketi münferit imza yetkisi Sicil Gazetesi\n"
            f"Tescil edilen hususlar {i}. ilan metni ve genel kurul")


def _senaryo():
    annexes = [
        PetitionAnnex(annex_number=1, title="Kira Sözleşmesi"),
        PetitionAnnex(annex_number=2, title="Banka Dekontu"),
        PetitionAnnex(annex_number=3, title="Noter İhtarnamesi"),
        PetitionAnnex(annex_number=5, title=GAZETE_BASLIK),
    ]
    docs = [
        _doc("Ek-1.pdf", "KİRA SÖZLEŞMESİ\nKiraya veren ve kiracı arasında 01.02.2010 tarihinde yapılmıştır"),
        _doc("Ek-2.pdf", "BANKA DEKONTU\nHavale tutarı 5.000,00 TL gönderen alıcı"),
        _doc("Ek-3.pdf", "NOTER İHTARNAMESİ\nYevmiye no 123 ihtar eden muhatap"),
    ] + [_doc(n, _gazete_sayfasi(i)) for i, n in enumerate(GAZETE_ADLAR)]
    return _analysis(*annexes), docs


def test_dosya_adindan_ek_numarasi_ayrilir():
    f = mt._file_annex_no
    assert f("Ek-5.pdf") == 5
    assert f("Ek - 5 16 Aralık 2011 - 1.pdf") == 5
    assert f("Ek -5 26 Aralık 2012.pdf") == 5
    assert f("EK 12 sozlesme.pdf") == 12
    assert f("ek5_a.pdf") == 5
    assert f("Ek No 7.pdf") == 7
    # sahte pozitifler
    assert f("Ekim 2024 raporu.pdf") is None
    assert f("Ek.pdf") is None
    assert f("Teklif 5.pdf") is None
    assert f("Ek-1 ve Ek-2.pdf") is None       # çelişkili / belirsiz
    assert f("Ek-5 2011.pdf") == 5             # yıl ek numarası sayılmaz


def test_gazete_sayfalari_ek5e_eslesir():
    analiz, docs = _senaryo()
    rapor = mt.match_annexes(analiz, docs, threshold=60.0, use_llm=False)
    adlar = {d.id: d.original_name for d in docs}
    ek5 = sorted(adlar[m.document_id] for m in rapor.matches if m.annex_number == 5)
    assert ek5 == sorted(GAZETE_ADLAR)
    assert 5 not in rapor.unmatched_annexes
    # her belge kendi ekine gitti (Ek-1/2/3 bozulmadı)
    for no, ad in ((1, "Ek-1.pdf"), (2, "Ek-2.pdf"), (3, "Ek-3.pdf")):
        assert [adlar[m.document_id] for m in rapor.matches if m.annex_number == no] == [ad]
    assert not rapor.unmatched_documents
    gerekce = next(m for m in rapor.matches if m.annex_number == 5).rationale
    assert "dosya adı" in gerekce.lower()


def test_dosya_adi_icerigi_ezmez():
    """Dosya adı yanlış ek numarası taşısa bile içeriği (esas/karar no) açıkça başka eki gösteriyorsa içerik kazanır."""
    a1 = PetitionAnnex(annex_number=1, title="Yargıtay 11. Hukuk Dairesi’nin 2017/1111 E., 2019/2222 K. sayılı Kararı")
    a2 = PetitionAnnex(annex_number=2, title="Banka Dekontu")
    karar = _doc("Ek-2.pdf", "T.C. YARGITAY 11. HUKUK DAİRESİ KARAR\nEsas No: 2017/1111\nKarar No: 2019/2222")
    dekont = _doc("Ek-1.pdf", "BANKA DEKONTU\nHavale tutarı 5.000,00 TL")
    rapor = mt.match_annexes(_analysis(a1, a2), [karar, dekont], threshold=60.0, use_llm=False)
    adlar = {d.id: d.original_name for d in (karar, dekont)}
    atama = {m.annex_number: adlar[m.document_id] for m in rapor.matches}
    assert atama == {1: "Ek-2.pdf", 2: "Ek-1.pdf"}


def test_ek5_belgeleri_dosya_adindaki_tarih_sirasiyla_dizilir():
    analiz, docs = _senaryo()
    rapor = mt.match_annexes(analiz, docs, threshold=60.0, use_llm=False)
    adlar = {d.id: d.original_name for d in docs}
    sirali = [adlar[m.document_id] for m in sorted((m for m in rapor.matches if m.annex_number == 5),
                                                   key=lambda m: m.order_in_annex)]
    assert sirali[:6] == ["Ek - 5 12 Mart 2011 - 1.pdf", "Ek - 5 12 Mart 2011 - 2.pdf", "Ek -5 3 Mayıs 2012.pdf",
                          "Ek-5 9 Nisan 2013 - 1.pdf", "Ek-5 9 Nisan 2013 - 2.pdf", "EK 5 1 Eylül 2014.pdf"]


def test_eposta_eki_genel_adi_etiket_sayilmaz():
    """E-posta/arşiv içinden çıkan "ek_01.pdf" gibi genel adlar (parent_id dolu) ek etiketi değildir."""
    analiz = _analysis(PetitionAnnex(annex_number=1, title="Zorvan Mimarlık raporu"))
    ic = _doc("ek_01.pdf", "Bambaşka bir metin")
    ic.parent_id = "eposta-1"
    ust = _doc("Ek-1.pdf", "Bambaşka bir metin")
    scores = {}
    for d in (ic, ust):
        c = mt._build_cands([d])[0]
        scores[d.original_name] = c.file_annex
    assert scores == {"ek_01.pdf": None, "Ek-1.pdf": 1}
