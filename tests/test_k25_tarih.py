"""K25: tarih çözümleme — YAPAY kurgular (gerçek içerik yok)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from src.ai_local.document_splitter import detect_doc_type, extract_dates
from src.parsers.petition_analyzer import analyze_petition
from scripts.sentetik.dilekce import write_docx


def test_ingilizce_uzun_tarih_bicimleri():
    # tırnak/OCR gürültüsü ve "of": 23" of October 2019
    assert date(2019, 10, 23) in extract_dates('Date: 23" of October 2019 prepared by X')
    assert date(2019, 10, 23) in extract_dates("dated 23rd of October, 2019")
    assert date(2021, 3, 5) in extract_dates("5th March 2021")
    assert date(2021, 3, 5) in extract_dates("March 5th, 2021")
    # eski biçimler bozulmaz
    assert date(2020, 10, 20) in extract_dates("20.10.2020 ve 2020-10-24")


def _petition(tmp_path: Path, paras: list[str]):
    return analyze_petition(write_docx(paras, tmp_path / "d.docx"), use_llm=False)


def test_goreli_tarih_ertesi_gun(tmp_path):
    a = _petition(tmp_path, [
        "Taraflar 12.03.2021 tarihinde ödemeyi yapmıştır (EK-1).",
        "Ertesi gün karşı taraftan gelen yazıda hesabın değiştiği bildirilmiştir (Bkz. EK-2).",
    ])
    byn = {x.annex_number: x for x in a.annexes}
    assert date(2021, 3, 12) in byn[1].expected_dates
    assert date(2021, 3, 13) in byn[2].expected_dates


def test_goreli_tarih_gun_sonra_ve_ayni_gun(tmp_path):
    a = _petition(tmp_path, [
        "Sözleşme 31.05.2022 tarihinde imzalanmıştır (EK-1).",
        "İki gün sonra teslim tutanağı düzenlenmiştir (EK-2).",
    ])
    byn = {x.annex_number: x for x in a.annexes}
    assert date(2022, 6, 2) in byn[2].expected_dates


def test_goreli_tarih_acik_tarih_varsa_dokunulmaz(tmp_path):
    a = _petition(tmp_path, [
        "Ödeme 12.03.2021 tarihinde yapılmıştır (EK-1).",
        "Ertesi gün, 20.03.2021 tarihinde yazı gönderilmiştir (EK-2).",
    ])
    byn = {x.annex_number: x for x in a.annexes}
    assert byn[2].expected_dates == [date(2021, 3, 20)]


def test_goreli_tarih_oncul_yoksa_eklenmez(tmp_path):
    a = _petition(tmp_path, ["Ertesi gün yazı gönderilmiştir (EK-1)."])
    assert a.annexes[0].expected_dates == []


def test_eposta_arayuz_dugmesi_teklif_turu_sayilmaz():
    # Outlook toplantı yanıt çubuğu: "Kabul Et / Reddet / Yeni Zaman Teklif Et" belge türü "Teklif" değildir
    txt = "Kabul Et   Kesin Olmayan   Reddet   Yeni Zaman Teklif Et\nkimden: a@b.com\nkonu: toplantı"
    assert detect_doc_type(txt)[0] != "Teklif"
    # OCR düğme kenarlığını harfe yapıştırır: "Teklif Etv"
    assert detect_doc_type(txt.replace("Teklif Et", "Teklif Etv"))[0] != "Teklif"
    # gerçek teklif belgesi etkilenmez
    assert detect_doc_type("FİYAT TEKLİFİ\nSayın yetkili, ekte teklifimiz yer almaktadır")[0] == "Teklif"


def test_goreli_tarih_ayni_gun_ve_alti_gun(tmp_path):
    a = _petition(tmp_path, [
        "Fatura 10.05.2022 tarihinde kesilmiştir (EK-1).",
        "Aynı gün ödeme dekontu düzenlenmiştir (EK-2).",
        "Altı gün sonra teslim tutanağı imzalanmıştır (EK-3).",
    ])
    byn = {x.annex_number: x for x in a.annexes}
    assert date(2022, 5, 10) in byn[2].expected_dates
    assert date(2022, 5, 16) in byn[3].expected_dates
