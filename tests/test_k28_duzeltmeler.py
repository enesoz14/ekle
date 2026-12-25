"""04.11.2026 — K28 denetimi bulguları: wrap_line O(n log n), ceviri_ver doğrulama/günlük/tampon,
bayrak kapalıyken istemci çevirisi arayüz bilgisi, 1280x720'de 'Dil' sütunu. Yalnız yapay veri."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import json  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import pymupdf  # noqa: E402
import pytest  # noqa: E402

from src import features  # noqa: E402
from src.mcp_server import gunluk  # noqa: E402
from src.pdf_engine import translator_stamper as ts  # noqa: E402
from tests.test_mcp_ceviri_disa import _onayla, arac_cagir, arac_json  # noqa: E402
from tests.test_mcp_ceviri_ver import _sayfalar, _yabanci_oturum  # noqa: E402,F401


@pytest.fixture(autouse=True)
def yerel_ceviri_kapali(monkeypatch):
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", False)


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panel ayarları gerçek kayıt defterine yazılmasın (test_ceviri_askiya.py ile aynı yalıtım)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


# --------------------------------------------------------------------------- (1) wrap_line
def _eski_wrap_line(line, font, size, width):
    """K28 öncesi uygulama (referans): normal metinde çıktı birebir aynı kalmalı."""
    if not line.strip():
        return [""]
    indent = len(line) - len(line.lstrip(" "))
    words = line.strip().split(" ")
    out, cur = [], " " * indent
    for w in words:
        cand = f"{cur} {w}" if cur.strip() else f"{cur}{w}"
        if font.text_length(cand, fontsize=size) <= width:
            cur = cand
            continue
        if cur.strip():
            out.append(cur)
        cur = w
        while font.text_length(cur, fontsize=size) > width and len(cur) > 1:
            cut = len(cur)
            while cut > 1 and font.text_length(cur[:cut], fontsize=size) > width:
                cut -= 1
            out.append(cur[:cut])
            cur = cur[cut:]
    if cur.strip():
        out.append(cur)
    return out or [""]


def _font():
    return ts.get_fonts().reg


def test_wrap_line_8000_karakter_bosluksuz_hizli() -> None:
    f = _font()
    for metin in ("A" * 8000, "Wi" * 4000, "ğ" * 8000):
        t0 = time.perf_counter()
        satirlar = ts.wrap_line(metin, f, 10.5, 470.0)
        sure = time.perf_counter() - t0
        assert sure < 2.0, sure
        assert "".join(satirlar) == metin
        assert all(f.text_length(s, fontsize=10.5) <= 470.0 or len(s) == 1 for s in satirlar)


@pytest.mark.parametrize("metin", [
    "Kısa bir cümle.",
    "Taraflar arasındaki kira sözleşmesi uyarınca kiracı aylık bedeli her ayın beşinde ödemekle yükümlüdür. " * 6,
    "   girintili satır " + "kelime " * 80,
    "x" * 300 + " sonra normal kelimeler gelir " + "y" * 200,
    "IIIIIIIIII WWWWWWWWWW " * 40,
    ("IWiwğÖ" * 7 + "mmmmmWWW" * 5) * 6,
    "a " + "".join(chr(65 + (i * 7) % 26) * (1 + i % 5) for i in range(150)),
    "",
    "   ",
])
def test_wrap_line_normal_metin_birebir_ayni(metin: str) -> None:
    f = _font()
    assert ts.wrap_line(metin, f, 10.5, 470.0) == _eski_wrap_line(metin, f, 10.5, 470.0)
    assert ts.wrap_line(metin, f, 8.5, 90.0) == _eski_wrap_line(metin, f, 8.5, 90.0)


# --------------------------------------------------------------------------- (1b) tek kelime sınırı
def test_ceviri_ver_cok_uzun_kelime_turkce_hata(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    hata, metin = arac_cagir(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": [{"sayfa": 1, "metin": "A" * 5000}], "onayla": True})
    assert hata and "kelime" in metin.lower() and "300" in metin
    assert m.id not in oturum.engine.translations
    # normal uzunlukta kelimeler geçer
    sonuc = arac_json(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": [{"sayfa": 1, "metin": ("kelime " * 100)}], "onayla": True})
    assert sonuc["ceviri_baglandi"] is True


# --------------------------------------------------------------------------- (2) boş normalize
@pytest.mark.parametrize("metin", ["\u200b\u200b", "\x00\x01\x02", " \u200b \u00ad \u200d", "\ufeff"])
def test_ceviri_ver_normalize_sonrasi_bos_reddedilir(tmp_path: Path, metin: str) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    hata, ileti = arac_cagir(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": [{"sayfa": 1, "metin": metin}], "onayla": True})
    assert hata and "boş" in ileti
    assert m.id not in oturum.engine.translations
    assert [k for k in gunluk.satirlar(oturum.engine.output_dir) if str(k.get("olay", "")).startswith("ceviri_")] == []


def test_ceviri_ver_normalize_edilmis_metin_kullanilir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    arac_json(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": [{"sayfa": 1, "metin": "Merhaba\u200b dünya"}], "onayla": True})
    assert "\u200b" not in oturum.engine.translations[m.id].translated_text


# --------------------------------------------------------------------------- (4) günlük sırası
def _olaylar(oturum) -> list[str]:
    return [k["olay"] for k in gunluk.satirlar(oturum.engine.output_dir)
            if str(k.get("olay", "")).startswith("ceviri_")]


def test_gunluk_alindi_uygula_tamamlandi(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert _olaylar(oturum) == ["ceviri_alindi", "ceviri_tamamlandi"]
    kayit = [k for k in gunluk.satirlar(oturum.engine.output_dir) if k["olay"] == "ceviri_tamamlandi"][0]
    assert "GIZLI" not in json.dumps(kayit)          # metin günlüğe yazılmaz


def test_gunluk_uygulama_basarisizsa_basarisiz_olayi(tmp_path: Path, monkeypatch) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)

    def patla(*a, **k):
        raise ValueError("deneme hatası")

    monkeypatch.setattr(oturum, "set_client_translation", patla)
    hata, _ = arac_cagir(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert hata
    assert _olaylar(oturum) == ["ceviri_alindi", "ceviri_basarisiz"]


def test_gunluk_eksik_sayfada_tamamlandi_yazilmaz(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path, sayfa=2)
    _onayla(oturum)
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert _olaylar(oturum) == ["ceviri_alindi"]
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(2), "onayla": True})
    assert _olaylar(oturum) == ["ceviri_alindi", "ceviri_alindi", "ceviri_tamamlandi"]


# --------------------------------------------------------------------------- (5) tampon temizliği
def test_tampon_yeniden_eslestirmede_temizlenir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path, sayfa=2)
    _onayla(oturum)
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    durum = server.oturum_durumu
    assert durum.ceviri_tamponu
    arac_json(server, "ek_eslestir", {})              # eşleşme zaten var: yeniden çalışmaz, tampon korunur
    assert durum.ceviri_tamponu
    oturum.engine.matching = None                     # yeniden eşleştirme gerekirse
    arac_json(server, "ek_eslestir", {})
    assert durum.ceviri_tamponu == {}


# --------------------------------------------------------------------------- (3) arayüz bilgisi
def test_panel_bayrak_kapali_ceviri_hazir_bilgisi(qapp) -> None:
    from src.ui.widgets.export_panel import ExportPanel

    p = ExportPanel()
    p.set_translation_info(0, 0, 0, 0, 0, n_ready=2)
    t = p.translate_info.text()
    assert "2 belgenin Türkçe çevirisi hazır" in t and "çeviri + orijinal" in t
    assert "orijinal haliyle eklenir" not in t and "qwen" not in t.lower()
    p.set_translation_info(0, 0, 0, 1, 1, n_ready=2)
    t = p.translate_info.text()
    assert "1 belge yabancı dilde" in t and "2 belgenin Türkçe çevirisi hazır" in t
    p.set_translation_info(0, 0, 0, 0, 0)
    assert p.translate_info.text() == "Yabancı dilde belge yok."


def test_pencere_istemci_cevirisi_varken_orijinal_uyarisi_yok(qapp, tmp_path: Path) -> None:
    from PyQt6.QtWidgets import QApplication
    from src.ui.main_window import MainWindow
    from tests.test_ceviri_askiya import _eslesmis

    oturum, m1 = _eslesmis(tmp_path)
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    try:
        win.refresh_all()
        QApplication.processEvents()
        assert win.export_panel.translate_info.text().startswith("1 belge yabancı dilde")
        oturum.set_client_translation([m1.id], "Türkçe çeviri metni")
        win.refresh_all()
        QApplication.processEvents()
        t = win.export_panel.translate_info.text()
        assert "orijinal haliyle" not in t
        assert "1 belgenin Türkçe çevirisi hazır" in t
        assert "orijinal haliyle" not in win.kpi_translate.sub.text() if hasattr(win.kpi_translate, "sub") else True
    finally:
        win.close()


# --------------------------------------------------------------------------- (6) Dil sütunu
def test_dil_sutunu_1280x720_ingilizce_tam_gorunur(qapp, tmp_path: Path) -> None:
    from PyQt6.QtWidgets import QApplication
    from src.ui.main_window import MainWindow
    from src.ui.widgets.match_tree import C_LANG, C_TR
    from tests.test_ceviri_askiya import _eslesmis

    oturum, m1 = _eslesmis(tmp_path)
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    try:
        win.refresh_all()
        QApplication.processEvents()
        tree = win.tree
        assert tree.isColumnHidden(C_TR)
        fm = tree.fontMetrics()
        assert tree.header().sectionSize(C_LANG) >= fm.horizontalAdvance("İngilizce") + 12
        assert tree.header().sectionSize(C_LANG) >= tree.sizeHintForColumn(C_LANG)
    finally:
        win.close()
