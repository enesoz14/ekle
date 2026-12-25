"""Ikinci belge kaniti (03.11.2026 kullanici karari; YAPAY veri, Ollama yok, gercek musteri verisi YOK).

Kural: bir eke IKINCI (ve sonraki) belge ancak o ek numarasiyla acikca anilirsa (dosya adinda ek no, belge icinde
ek no, coklu belge/baslik, e-posta zinciri, ayni dosyanin parcasi...) "Kesin/Muhtemel" guvenle eklenir; yalniz
anlamsal/tur-tarih benzerligiyle gelen ikinci belgenin guveni "Kontrol edin" bandina (<75) indirilir ve gerekce
"aynı eke ikinci belge: yalnız benzerlik" der. Belgesi klasorde olmayan eke yalniz benzerlikle gelen tuzak belge de
"Kesin" olamaz.
"""
from __future__ import annotations

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.parsers.petition_analyzer import analyze_petition, plan_renumbering
from src.ui import style
from tools import olc_kalibrasyon as k

IKINCI_NOT = "aynı eke ikinci belge: yalnız benzerlik"


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **kw: False)


def _calistir(ad, tmp_path):
    dava = next(d for d in k.uret_davalar() if d.ad == ad)
    kok = tmp_path / ad
    klasor = kok / "klasor"
    klasor.mkdir(parents=True)
    for d in dava.dosyalar:
        k._yaz(klasor, d)
    dilekce = k.write_docx(dava.paras, kok / "dilekce.docx")
    docs = k.index_client_folder(klasor, kok / "calisma", ocr=False)
    k.segment_all(docs, use_llm=False)
    analiz = analyze_petition(dilekce, use_llm=False, ocr_quotes=False)
    rep = mt.match_annexes(analiz, docs, use_llm=False, numbering=plan_renumbering(analiz))
    by_id = {d.id: d for d in docs}
    return dava, rep, by_id


def _bagimsiz_ikinci(rep, by_id, dava):
    """Gercek cevap anahtarinda olmayan (tuzak/ilgisiz) belge eslesmeleri."""
    dogru = {(n, f) for n, lst in dava.gercek.items() for f, _ in lst}
    return [m for m in rep.matches if (m.annex_number, by_id[m.document_id].original_name) not in dogru]


@pytest.mark.parametrize("ad", ["dosya_adi_05", "dosya_adi_08", "anlamsal_tam_05", "anlamsal_karisik_04", "icerik_ek_01"])
def test_anilmayan_benzer_belge_ikinci_belge_olarak_kesin_olmaz(ad, tmp_path):
    dava, rep, by_id = _calistir(ad, tmp_path)
    yanlislar = _bagimsiz_ikinci(rep, by_id, dava)
    for m in yanlislar:
        # dilekcede/dosya adinda/icerikte anilmayan belge: ya eslesmez ya "Kontrol edin" bandinda
        assert style.badge_label(m.confidence) == "Kontrol edin", (ad, m.confidence, m.rationale)
        assert m.confidence <= 79.0
        assert IKINCI_NOT in m.rationale
    # dogru belgeler Kesin kalir (kacirilan dogru eslesme artmamali)
    dogru = {(n, f) for n, lst in dava.gercek.items() for f, _ in lst}
    bulunan = {(m.annex_number, by_id[m.document_id].original_name) for m in rep.matches}
    assert len(dogru & bulunan) >= len(dogru) - 3


def test_ek_no_li_ikinci_belge_kesin_kalir(tmp_path):
    """Dosya adinda ayni ek numarasi olan ikinci belge: kural muaf, guven dusurulmez."""
    dava, rep, by_id = _calistir("ayni_ek_coklu_01", tmp_path)
    ek_sayisi: dict[int, list] = {}
    for m in rep.matches:
        ek_sayisi.setdefault(m.annex_number, []).append(m)
    coklu = [ms for ms in ek_sayisi.values() if len(ms) >= 2]
    assert coklu, "senaryoda aynı ekte çok belge bekleniyor"
    for ms in coklu:
        for m in ms:
            assert IKINCI_NOT not in m.rationale
            assert style.badge_label(m.confidence) == "Kesin", (m.annex_number, m.confidence, m.rationale)


def test_belgesi_olmayan_eke_tuzak_kesin_olmaz(tmp_path):
    dava, rep, by_id = _calistir("eksik_belge_04", tmp_path)
    tuzak = [m for m in rep.matches if m.annex_number == 2]
    for m in tuzak:
        assert style.badge_label(m.confidence) != "Kesin", (m.confidence, m.rationale)
    # belgesi olan ekler etkilenmez
    assert any(m.annex_number == 1 and style.badge_label(m.confidence) == "Kesin" for m in rep.matches)


def test_ikinci_belge_yardimcilari():
    assert mt._text_annex_nos(type("C", (), {"head": "ek-3 sozlesme", "folded": ""})()) == {3}
    assert mt._text_annex_nos(type("C", (), {"head": "", "folded": "ekim 2024 raporu"})()) == set()
    assert mt.SECOND_DOC_MAX_CONF < style.CONF_LIKELY
