"""Okunmayan (desteklenmeyen tür) dosyaların denetleyicide özetlenmesi (2.2b) testleri.

Yapay dilekçe + yapay klasör (``tmp_path``) kullanılır; Ollama gerekmez (``use_llm=False``).
"""

from __future__ import annotations

import os
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")   # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path

import pymupdf
import pytest
from PyQt6.QtWidgets import QApplication

from scripts.sentetik import dilekce as dk
from src.ui.controller import EkleController

app = QApplication.instance() or QApplication([])   # offscreen arayüz testleri için tek uygulama örneği

PARAS = [
    "17. ASLİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "KONU : Beyanlarımızın sunumudur.",
    "AÇIKLAMALAR",
    "Taraflar arasındaki kira sözleşmesi EK-1 ile sunulmuştur.",
    "Ödemeye ilişkin banka dekontu EK-2 ile sunulmuştur.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
    "Davacı Vekili Av. Örnek Avukat",
]


def _klasor_kur(kok: Path) -> Path:
    """Bir geçerli PDF + desteklenmeyen türler + atlanması gereken sistem dosyaları."""
    klasor = kok / "gelen"
    (klasor / "alt").mkdir(parents=True)
    with pymupdf.open() as doc:
        sayfa = doc.new_page()
        sayfa.insert_text((72, 72), "KIRA SOZLESMESI\nTaraflar asagidaki hususlarda anlasmistir.")
        doc.save(klasor / "kira.pdf")
    (klasor / "tablo.xlsx").write_bytes(b"PK\x03\x04 yapay tablo")
    (klasor / "foto.heic").write_bytes(b"yapay fotograf")
    (klasor / "alt" / "notlar.txt").write_bytes(b"yapay not")
    (klasor / "Thumbs.db").write_bytes(b"yapay onbellek")
    (klasor / "~$taslak.docx").write_bytes(b"yapay kilit dosyasi")
    return klasor


def _kopya_klasoru(kok: Path) -> Path:
    """Aynı baytları taşıyan iki PDF (birebir kopya) içeren yapay klasör."""
    klasor = kok / "kopyali"
    klasor.mkdir(parents=True)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "BANKA DEKONTU\nTutar: 1.000,00 TL")
        doc.save(klasor / "dekont_ocak.pdf")
    shutil.copyfile(klasor / "dekont_ocak.pdf", klasor / "dekont_ocak (1).pdf")   # bayt bayt aynı
    return klasor


@pytest.fixture()
def kopyali_denetleyici(tmp_path: Path) -> EkleController:
    """Klasöründe birebir aynı iki PDF bulunan denetleyici (indeksleme çalıştırılmış)."""
    dilekce = dk.write_docx(PARAS, tmp_path / "dilekce.docx")
    klasor = _kopya_klasoru(tmp_path)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, tmp_path / "cikti"
    ctl.run_analysis(lambda kind, ctx: False)
    return ctl


@pytest.fixture()
def denetleyici(tmp_path: Path) -> EkleController:
    """Dilekçe + klasör kurulmuş, analiz akışı 'Hayır' yanıtlarıyla çalıştırılmış denetleyici."""
    dilekce = dk.write_docx(PARAS, tmp_path / "dilekce.docx")
    klasor = _klasor_kur(tmp_path)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, tmp_path / "cikti"
    ctl.run_analysis(lambda kind, ctx: False)
    return ctl


def test_okunamayan_turler_indekslemeden_sonra_listelenir(denetleyici: EkleController) -> None:
    adlar = [p.name for p in denetleyici.unsupported_files]
    assert set(adlar) == {"tablo.xlsx", "foto.heic", "notlar.txt"}
    assert "kira.pdf" not in adlar        # geçerli PDF listede değil
    assert "Thumbs.db" not in adlar       # is_skipped ile atlanan sistem dosyaları listede değil
    assert "~$taslak.docx" not in adlar
    # indeksleme değişmedi: yalnız geçerli PDF belge oldu
    assert len(denetleyici.documents) == 1
    assert denetleyici.documents[0].original_name == "kira.pdf"


def test_unsupported_summary_bos_metin() -> None:
    ctl = EkleController(use_llm=False)
    assert ctl.unsupported_files == []
    assert ctl.unsupported_summary() == ""


def test_unsupported_summary_dosya_adlarini_yazar() -> None:
    ctl = EkleController(use_llm=False)
    ctl.unsupported_files = [Path("a.xlsx"), Path("b.heic")]
    assert ctl.unsupported_summary() == "Okunmayan dosyalar (desteklenmeyen tür): a.xlsx, b.heic"


def test_cekmecede_bilgi_satiri_metni_gosterir(denetleyici: EkleController) -> None:
    from src.ui.widgets.drawer import UnmatchedDrawer

    cekmece = UnmatchedDrawer(denetleyici)
    etiket = cekmece.unsupported_label
    assert not etiket.isHidden()                    # metin varken etiket görünür
    metin = etiket.text()
    assert metin.startswith("Okunmayan dosyalar")
    assert "tablo.xlsx" in metin and "foto.heic" in metin     # dosyalar tek satırda sayılır
    assert "Thumbs.db" not in metin                 # atlanan sistem dosyaları yazılmaz


def test_cekmecede_bilgi_satiri_bossa_gizli(tmp_path: Path) -> None:
    from src.ui.widgets.drawer import UnmatchedDrawer

    dilekce = dk.write_docx(PARAS, tmp_path / "dilekce.docx")
    klasor = tmp_path / "gelen"
    klasor.mkdir()
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "KIRA SOZLESMESI\nTaraflar asagidaki hususlarda anlasmistir.")
        doc.save(klasor / "kira.pdf")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, tmp_path / "cikti"
    ctl.run_analysis(lambda kind, ctx: False)
    assert ctl.unsupported_summary() == ""

    cekmece = UnmatchedDrawer(ctl)
    assert cekmece.unsupported_label.isHidden()     # özet boşken etiket gizli
    assert cekmece.unsupported_label.text() == ""


def test_duplicate_summary_gruplari_yazar(kopyali_denetleyici: EkleController) -> None:
    ctl = kopyali_denetleyici
    # indekslemeden sonra kopya grupları doldurulmuş (tek grup, iki üye)
    assert len(ctl.duplicate_groups) == 1
    assert sorted(d.original_name for d in ctl.duplicate_groups[0]) == [
        "dekont_ocak (1).pdf", "dekont_ocak.pdf"]
    metin = ctl.duplicate_summary()
    assert metin.startswith("Birebir aynı dosyalar: ")
    assert "dekont_ocak.pdf" in metin and " = " in metin
    # fazlası kısaltılır: 5 grup -> ilk 3 yazılır, "(+2 grup)" eklenir
    ctl.duplicate_groups = ctl.duplicate_groups * 5
    assert ctl.duplicate_summary().endswith("(+2 grup)")
    assert "(+" not in ctl.duplicate_summary(en_cok=5)
    # grup yoksa metin boş
    ctl.duplicate_groups = []
    assert ctl.duplicate_summary() == ""


def test_cekmecede_iki_ozet_alt_alta(kopyali_denetleyici: EkleController) -> None:
    from src.ui.widgets.drawer import UnmatchedDrawer

    ctl = kopyali_denetleyici
    ctl.unsupported_files = [Path("tablo.xlsx"), Path("foto.heic")]   # okunmayan özet de dolu
    cekmece = UnmatchedDrawer(ctl)
    etiket = cekmece.unsupported_label
    assert not etiket.isHidden()
    satirlar = etiket.text().split("\n")
    assert len(satirlar) == 2
    assert satirlar[0].startswith("Okunmayan dosyalar") and "tablo.xlsx" in satirlar[0]
    assert satirlar[1].startswith("Birebir aynı dosyalar") and "dekont_ocak" in satirlar[1]


def test_cekmecede_yalniz_kopya_satiri(kopyali_denetleyici: EkleController) -> None:
    from src.ui.widgets.drawer import UnmatchedDrawer

    ctl = kopyali_denetleyici
    assert ctl.unsupported_files == []          # okunmayan dosya yok
    cekmece = UnmatchedDrawer(ctl)
    metin = cekmece.unsupported_label.text()
    assert not cekmece.unsupported_label.isHidden()
    assert metin.startswith("Birebir aynı dosyalar")
    assert "Okunmayan dosyalar" not in metin     # boş özet satırı yazılmaz


def test_unsupported_summary_fazlasini_kisaltir() -> None:
    ctl = EkleController(use_llm=False)
    ctl.unsupported_files = [Path(f"{i}.xlsx") for i in range(1, 8)]   # 7 dosya
    assert ctl.unsupported_summary() == (
        "Okunmayan dosyalar (desteklenmeyen tür): 1.xlsx, 2.xlsx, 3.xlsx, 4.xlsx, 5.xlsx (+2 dosya)")
    assert ctl.unsupported_summary(en_cok=7).endswith("7.xlsx")
    assert "(+" not in ctl.unsupported_summary(en_cok=7)
