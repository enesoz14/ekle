"""04.11.2026 — Yerel çeviri ilk sürümde ASKIDA (`src/features.py`, varsayılan KAPALI).

Kapalıyken: arayüzde 'Çeviri Yap' kutusu/sütunu açılmaz, çıktı üretiminde hiçbir belge için yerel çeviri
çalışmaz (yalnız orijinal), yabancı belge bilgi satırı görünür, eski kayıtlı oturumlar çökmeden yüklenir.
Açıkken (EKLE_YEREL_CEVIRI=1): eski davranış korunur. Offscreen Qt; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

import pymupdf  # noqa: E402
import pytest  # noqa: E402

from src import features  # noqa: E402
from src.models.schemas import ExportMode, PageVariant, SessionStage, TranslationResult  # noqa: E402
from src.pdf_engine import translator_stamper as ts  # noqa: E402
from src.session import CaseSession  # noqa: E402
from tests.test_mcp_ceviri_disa import ekteki_eslesmeler, eslesmis_oturum  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HINT = "bu sürümde yerel çeviri yoktur, belgeler orijinal haliyle eklenir"


def _bayrak(monkeypatch, acik: bool) -> None:
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", acik)


def _yabanci(oturum: CaseSession) -> list:
    """Dekont ('id' algılanıyor) ve EK-1 belgesi yabancı dilli; geri kalanı Türkçe."""
    motor = oturum.engine
    m1 = ekteki_eslesmeler(oturum, 1)[0]
    for b in motor.documents:
        dil = "en" if b.id == m1.document_id else "tr"
        b.language = dil
        for seg in b.segments:
            seg.language = dil
    return [m1]


def _eslesmis(tmp_path: Path):
    """Eşleşmiş yapay oturum; EK-1 yabancı. (oturum, yabancı eşleşme)"""
    oturum, _server = eslesmis_oturum(tmp_path)
    (m1,) = _yabanci(oturum)
    for m in oturum.engine.matching.matches:          # eşleştiricinin dil varsayımından kalan işaretleri sıfırla
        m.translate = False
    return oturum, m1


def _kapat_isaretleri(oturum: CaseSession) -> None:
    """Eşleştirme sonrası bayrak AÇIKKEN işaretler (eski kayıt benzetimi)."""
    for m in oturum.engine.matching.matches:
        m.translate = oturum.engine.is_foreign(m)


def _sahte_ceviri(monkeypatch) -> list[str]:
    cagrilar: list[str] = []

    def sahte(text, source_language, use_llm):
        cagrilar.append(source_language)
        return "YEREL CEVIRI METNI", "sahte-yerel-model"

    monkeypatch.setattr(ts, "_translate", sahte)
    return cagrilar


def _varyantlar(oturum: CaseSession, ek: int = 1) -> list[PageVariant]:
    return [it.variant for it in oturum.engine.plan.items if it.annex_number == ek]


# ----------------------------------------------------------------------------- bayrağın kendisi
def test_bayrak_varsayilan_kapali_ve_ortam_degiskeniyle_acilir() -> None:
    kod = "from src import features; print(features.yerel_ceviri_etkin())"
    temiz = {k: v for k, v in os.environ.items() if k != "EKLE_YEREL_CEVIRI"}
    kapali = subprocess.run([sys.executable, "-c", kod], cwd=ROOT, env=temiz,
                            capture_output=True, text=True, check=True)
    assert kapali.stdout.strip() == "False"
    acik = subprocess.run([sys.executable, "-c", kod], cwd=ROOT, env={**temiz, "EKLE_YEREL_CEVIRI": "1"},
                          capture_output=True, text=True, check=True)
    assert acik.stdout.strip() == "True"


def test_testlerde_bayrak_acik_baslar() -> None:
    """conftest, çeviri MOTORU testleri kapsam kaybetmesin diye oturumda bayrağı açar."""
    assert features.yerel_ceviri_etkin() is True


# ----------------------------------------------------------------------------- bayrak KAPALI: motor/denetleyici
def test_kapaliyken_isaret_kapali_ve_acilamaz(tmp_path: Path, monkeypatch) -> None:
    _bayrak(monkeypatch, False)
    oturum, m1 = _eslesmis(tmp_path)
    motor = oturum.engine
    assert motor.translate_enabled is False
    assert all(m.translate is False for m in motor.matching.matches)
    oturum.set_translate_all(True)
    assert motor.translate_enabled is False and m1.translate is False
    with pytest.raises(ValueError, match="yerel çeviri yok"):
        oturum.set_translate(m1.id, True)
    motor.set_translate(m1.id, True)                 # denetleyici düzeyinde de açılmaz
    assert m1.translate is False
    assert motor.translation_estimate() == (0, 0, 0)
    assert motor.untranslated_foreign() == [m1]      # yabancı belge görünür kalır (dil algılama kalır)


def test_kapaliyken_cikti_yerel_ceviri_calistirmaz_yalniz_orijinal(tmp_path: Path, monkeypatch) -> None:
    oturum, m1 = _eslesmis(tmp_path)
    _bayrak(monkeypatch, False)
    _kapat_isaretleri(oturum)                        # eski işaretler (translate=True) elde kalmış olsun
    assert m1.translate is True

    def yasak(*a, **k):
        raise AssertionError("yerel çeviri çalıştırılmamalı")

    monkeypatch.setattr(ts, "translate_segment", yasak)
    monkeypatch.setattr(ts, "_translate", yasak)
    sonuc = oturum.translate_and_export(ExportMode.SEPARATE_FOLDER)
    assert oturum.stage is SessionStage.EXPORTED
    assert oturum.engine.translations == {}
    assert _varyantlar(oturum, 1) == [PageVariant.SINGLE]            # tek belge: EK-X (proje kuralı)
    assert any(HINT in u for u in sonuc.warnings), sonuc.warnings
    assert not any("Çevir" in u for u in sonuc.warnings)
    assert m1.translate is False


def test_kapaliyken_coklu_belgeli_ek_belge_no_damgasi(tmp_path: Path, monkeypatch) -> None:
    oturum, m1 = _eslesmis(tmp_path)
    _bayrak(monkeypatch, False)
    diger = next(u for u in oturum.engine.matching.unmatched_documents)
    oturum.assign(1, diger.document_id, diger.segment_id)
    sonuc = oturum.translate_and_export(ExportMode.SEPARATE_FOLDER)
    ek1 = [it for it in oturum.engine.plan.items if it.annex_number == 1]
    assert [it.variant for it in ek1] == [PageVariant.SINGLE, PageVariant.SINGLE]
    assert [it.doc_no for it in ek1] == [1, 2]
    dosya = next(p for p in sonuc.separate_files if p.name.startswith("EK-1_"))
    with pymupdf.open(dosya) as pdf:
        metin = " ".join(p.get_text() for p in pdf)
    assert "EK-1 Belge No. 1" in metin and "Orijinal" not in metin and " TR" not in metin


def test_kapaliyken_elle_eklenen_yabanci_belge_cevirisiz(tmp_path: Path, monkeypatch) -> None:
    oturum, m1 = _eslesmis(tmp_path)
    _bayrak(monkeypatch, False)
    diger = next(u for u in oturum.engine.matching.unmatched_documents)
    d = oturum.engine.doc_by_id(diger.document_id)
    d.language = "en"
    for seg in d.segments:
        seg.language = "en"
    oturum.assign(2, diger.document_id, diger.segment_id)
    yeni = [m for m in oturum.engine.matching.matches if m.document_id == diger.document_id]
    assert yeni and all(m.translate is False for m in yeni)


# ----------------------------------------------------------------------------- bayrak AÇIK: eski davranış
def test_acikken_eski_davranis_ceviri_calisir(tmp_path: Path, monkeypatch) -> None:
    _bayrak(monkeypatch, True)
    oturum, m1 = _eslesmis(tmp_path)
    cagrilar = _sahte_ceviri(monkeypatch)
    oturum.set_translate_all(True)
    oturum.set_translate(m1.id, True)
    assert m1.translate is True and oturum.engine.translate_enabled is True
    sonuc = oturum.translate_and_export(ExportMode.SEPARATE_FOLDER)
    assert cagrilar == ["en"]
    assert oturum.engine.translations[m1.id].model == "sahte-yerel-model"
    assert _varyantlar(oturum, 1) == [PageVariant.TRANSLATION, PageVariant.ORIGINAL]
    assert not any(HINT in u for u in sonuc.warnings)


def test_acikken_isaretsiz_belge_uyarisi_eski_metin(tmp_path: Path, monkeypatch) -> None:
    _bayrak(monkeypatch, True)
    oturum, m1 = _eslesmis(tmp_path)
    _sahte_ceviri(monkeypatch)
    oturum.set_translate_all(False)
    sonuc = oturum.translate_and_export(ExportMode.SINGLE_MERGED)
    assert any("çevrilmeden eklendi" in u and "'Çevir' kutusunu" in u for u in sonuc.warnings)


# ----------------------------------------------------------------------------- eski kayıtlı oturum
def test_eski_oturum_bayrak_kapaliyken_cokmeden_yuklenir(tmp_path: Path, monkeypatch) -> None:
    _bayrak(monkeypatch, True)
    oturum, m1 = _eslesmis(tmp_path)
    _sahte_ceviri(monkeypatch)
    oturum.set_translate_all(True)
    oturum.translate()                                   # yerel çeviri üretildi, translate=True kayıtlı
    yol = oturum.save(tmp_path / "eski.json")
    assert oturum.engine.translations[m1.id].model == "sahte-yerel-model"

    _bayrak(monkeypatch, False)
    yeni = CaseSession(use_llm=False, ocr=False)
    uyarilar = yeni.load_into(yol)
    assert any("yerel çeviri yok" in u for u in uyarilar), uyarilar
    motor = yeni.engine
    assert motor.translate_enabled is False
    assert all(m.translate is False for m in motor.matching.matches)

    def yasak(*a, **k):
        raise AssertionError("yerel çeviri çalıştırılmamalı")

    monkeypatch.setattr(ts, "translate_segment", yasak)
    sonuc = yeni.export(ExportMode.SEPARATE_FOLDER)
    assert _varyantlar(yeni, 1) == [PageVariant.SINGLE]     # eski YEREL çeviri kullanılmaz
    assert any(HINT in u for u in sonuc.warnings)


def test_kapaliyken_istemci_cevirisi_yuklemede_korunur(tmp_path: Path, monkeypatch) -> None:
    _bayrak(monkeypatch, False)
    oturum, m1 = _eslesmis(tmp_path)
    oturum.engine.istemci_cevirisi_ekle([m1], "ISTEMCI TURKCE METIN")
    assert m1.translate is True
    yol = oturum.save(tmp_path / "istemci.json")
    yeni = CaseSession(use_llm=False, ocr=False)
    uyarilar = yeni.load_into(yol)
    assert not any("yerel çeviri yok" in u for u in uyarilar)
    m = yeni.engine.match_by_id(m1.id)
    assert m.translate is True
    yeni.export(ExportMode.SEPARATE_FOLDER)
    assert _varyantlar(yeni, 1) == [PageVariant.TRANSLATION, PageVariant.ORIGINAL]


def test_motor_ayni_pdf_icin_hazir_ceviri_llm_cagirmaz(tmp_path: Path, monkeypatch) -> None:
    """translate_segment(hazir_ceviri=...) LLM'e gitmez; model alanı istemci olarak işaretlenir."""
    def yasak(*a, **k):
        raise AssertionError("LLM çağrılmamalı")

    monkeypatch.setattr(ts, "_translate", yasak)
    kaynak = tmp_path / "k.pdf"
    with pymupdf.open() as d:
        d.new_page().insert_text((72, 72), "Hello")
        d.save(kaynak)
    sonuc = ts.translate_segment(kaynak, 0, 0, "doc1", None, "en", tmp_path / "o",
                                 hazir_ceviri="Merhaba dünya", hazir_model=features.ISTEMCI_MODEL)
    assert isinstance(sonuc, TranslationResult) and sonuc.model == "istemci"
    with pymupdf.open(sonuc.pdf_path) as pdf:
        assert "Merhaba dünya" in pdf[0].get_text()


# ----------------------------------------------------------------------------- arayüz
@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panel ayarları gerçek kayıt defterine yazılmasın (test_ui.py ile aynı yalıtım)."""
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def test_export_paneli_kapaliyken_kutu_gizli_bilgi_satiri(qapp, monkeypatch) -> None:
    from src.ui.widgets.export_panel import ExportPanel

    _bayrak(monkeypatch, False)
    p = ExportPanel()
    assert p.translate_check.isChecked() is False
    assert p.translate_check.isEnabled() is False and p.translate_check.isHidden() is True
    p.set_translation_info(0, 0, 0, 3, 3)
    assert p.translate_info.text() == "3 belge yabancı dilde; " + HINT + "."
    p.set_translation_info(0, 0, 0, 0, 0)
    assert p.translate_info.text() == "Yabancı dilde belge yok."
    assert "Bu sürümde yerel çeviri yok" in p.translate_info.toolTip()
    # Arayüz metinlerinde teknik ifade/model adı yok
    for w in (p.translate_info,):
        assert "qwen" not in w.text().lower() and "ollama" not in w.text().lower()


def test_export_paneli_acikken_eski_kutu_ve_tahmin(qapp, monkeypatch) -> None:
    from src.ui.widgets.export_panel import ExportPanel

    _bayrak(monkeypatch, True)
    p = ExportPanel()
    assert p.translate_check.isHidden() is False and p.translate_check.isChecked() is True
    p.set_translation_info(2, 5, 4, 2, 0)
    assert "yabancı belge (5 sayfa) çevrilecek" in p.translate_info.text()


def _pencere(tmp_path: Path, monkeypatch, acik: bool):
    from src.ui.main_window import MainWindow

    _bayrak(monkeypatch, acik)
    oturum, m1 = _eslesmis(tmp_path)
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    from PyQt6.QtWidgets import QApplication

    QApplication.processEvents()
    return win, oturum, m1


def test_agac_kapaliyken_cevir_sutunu_gizli_dil_kalir(qapp, tmp_path: Path, monkeypatch) -> None:
    from src.ui.widgets.match_tree import C_LANG, C_NAME, C_TR, ROLE_MATCH

    win, oturum, m1 = _pencere(tmp_path, monkeypatch, acik=False)
    try:
        tree = win.tree
        assert tree.isColumnHidden(C_TR) is True
        assert not tree.isColumnHidden(C_LANG)
        assert "Bu sürümde yerel çeviri yok" in tree.headerItem().toolTip(C_LANG)
        satirlar = [tree.topLevelItem(i).child(j) for i in range(tree.topLevelItemCount())
                    for j in range(tree.topLevelItem(i).childCount())]
        belge = next(it for it in satirlar if it.data(C_NAME, ROLE_MATCH) == m1.id)
        assert belge.text(C_LANG).strip() != ""                     # yabancı belge görünür
        assert belge.checkState(C_TR) == Qt_unchecked()
        # Kutu "işaretlenmeye çalışılsa" bile motor işaretlenmez
        tree._on_item_changed(belge, C_TR)
        assert m1.translate is False
        assert win.kpi_translate.title.text() == "Yabancı dilde belgeler"
        assert win.export_panel.translate_info.text().startswith("1 belge yabancı dilde")
        assert win.export_panel.translate_check.isHidden()
        win._on_translate_all(True)                                   # eski kanal: yok sayılır
        assert oturum.engine.translate_enabled is False and m1.translate is False
    finally:
        win.close()


def Qt_unchecked():
    from PyQt6.QtCore import Qt

    return Qt.CheckState.Unchecked


def test_agac_acikken_cevir_sutunu_gorunur(qapp, tmp_path: Path, monkeypatch) -> None:
    from src.ui.widgets.match_tree import C_NAME, C_TR, ROLE_MATCH

    win, oturum, m1 = _pencere(tmp_path, monkeypatch, acik=True)
    try:
        tree = win.tree
        assert tree.isColumnHidden(C_TR) is False
        satirlar = [tree.topLevelItem(i).child(j) for i in range(tree.topLevelItemCount())
                    for j in range(tree.topLevelItem(i).childCount())]
        belge = next(it for it in satirlar if it.data(C_NAME, ROLE_MATCH) == m1.id)
        assert belge.checkState(C_TR) is not None
        assert win.kpi_translate.title.text() == "Çevrilecek belgeler"
    finally:
        win.close()
