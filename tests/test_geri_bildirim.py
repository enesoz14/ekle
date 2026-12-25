"""“Geri Bildirim Gönder”: mailto bağlantısı, gövde ve sol panel düğmesi (11.11.2026)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from urllib.parse import parse_qs, unquote, urlsplit  # noqa: E402

import pytest  # noqa: E402

from src import geri_bildirim as gb  # noqa: E402
from src.version import APP_VERSION  # noqa: E402


def _coz(url: str) -> tuple[str, dict]:
    p = urlsplit(url)
    return p.path, {k: v[0] for k, v in parse_qs(p.query, keep_blank_values=True).items()}


def test_mailto_adres_konu_govde():
    govde = gb.govde(gb.sistem_bilgileri("ok", True, "qwen2.5:7b", "1920×1080, ölçek %125",
                                         isletim="Windows 11 Pro (10.0.26300)"))
    url = gb.mailto_url(govde)
    adres, q = _coz(url)
    assert url.startswith("mailto:enes.ozhan@outlook.com?")
    assert adres == "enes.ozhan@outlook.com"
    assert q["subject"] == "EKLE - Geri Bildirim"
    assert q["body"] == govde
    # “+” boşluk olarak KULLANILMAZ (Outlook “+” işaretini olduğu gibi gösterir).
    assert "+" not in url and "%20" in url and "%0D%0A" in url
    for parca in (f"EKLE sürümü: {APP_VERSION}", "İşletim sistemi: Windows 11 Pro (10.0.26300)",
                  "Yapay zekâ: Açık · hazır · qwen2.5:7b", "Ekran: 1920×1080, ölçek %125",
                  gb.BILGI_BASLIGI, gb.GIZLILIK_NOTU):
        assert parca in unquote(url)


def test_ai_kapali_ve_bilinmeyen_durum():
    s = gb.sistem_bilgileri("down", False, "", "", isletim="X")
    assert "Yapay zekâ: Kapalı · kapalı (Ollama'ya ulaşılamıyor)" in s
    assert not any(x.startswith("Ekran:") for x in s)
    assert "Yapay zekâ: Açık · denetleniyor" in gb.sistem_bilgileri(None, True, isletim="X")


def test_isletim_sistemi_metin_doner():
    ad = gb.isletim_sistemi()
    assert isinstance(ad, str) and ad


def test_aktif_model_hata_olursa_bos(monkeypatch):
    from src.ai_local import ollama_client

    def patla():
        raise RuntimeError("yok")

    monkeypatch.setattr(ollama_client, "aktif_model_secimi", patla)
    assert gb.aktif_model_adlari() == ""


def test_kopyalanacak_metin():
    m = gb.kopyalanacak_metin("gövde")
    assert m.startswith("Kime: enes.ozhan@outlook.com\r\nKonu: EKLE - Geri Bildirim")
    assert m.endswith("gövde")


# ------------------------------------------------------------------ sol panel
pytest.importorskip("PyQt6")


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_web_taslak_baglantilari():
    govde = "satır 1\r\nsatır 2 + ek"
    g = gb.gmail_url(govde)
    assert g.startswith("https://mail.google.com/mail/?view=cm&fs=1&to=enes.ozhan@outlook.com&su=")
    q = {k: v[0] for k, v in parse_qs(urlsplit(g).query).items()}
    assert q["su"] == gb.KONU and q["body"] == govde
    o = gb.outlook_url(govde)
    assert o.startswith("https://outlook.live.com/mail/0/deeplink/compose?to=enes.ozhan@outlook.com&subject=")
    q = {k: v[0] for k, v in parse_qs(urlsplit(o).query).items()}
    assert q["subject"] == gb.KONU and q["body"] == govde


def _secim_yap(monkeypatch, lp, dugme_adi: str) -> None:
    """Seçim penceresini göstermeden `dugme_adi` düğmesine basılmış gibi davranır."""
    def exec_sec(kutu):
        sec = next(b for b in kutu.buttons() if b.text() == dugme_adi)
        monkeypatch.setattr(kutu, "clickedButton", lambda: sec)
        return 0

    monkeypatch.setattr(lp.QMessageBox, "exec", exec_sec)
    monkeypatch.setattr(lp.QMessageBox, "information", lambda *a, **k: None)


def test_panel_dugme_ve_imza(qapp, monkeypatch):
    from src.ui.widgets import left_panel as lp

    monkeypatch.setattr(gb, "aktif_model_adlari", lambda: "qwen2.5:7b")
    panel = lp.LeftPanel()
    assert panel.geri_bildirim_btn.text().endswith("Geri Bildirim Gönder")
    assert panel.imza.text() == f"v{APP_VERSION} · Av. Enes Özhan"

    acilan = []
    monkeypatch.setattr(lp.QDesktopServices, "openUrl", lambda url: acilan.append(url.toString()) or True)
    panel.set_ollama(lp.OLLAMA_OK, [])
    _secim_yap(monkeypatch, lp, "E-posta Programım")
    panel.geri_bildirim_btn.click()
    assert len(acilan) == 1 and acilan[0].startswith("mailto:")
    _, q = _coz(acilan[0])
    assert q["subject"] == gb.KONU
    assert "Yapay zekâ: Açık · hazır · qwen2.5:7b" in q["body"]


@pytest.mark.parametrize("dugme, onek", [("Gmail", "https://mail.google.com/"),
                                         ("Outlook", "https://outlook.live.com/")])
def test_panel_web_secenekleri(qapp, monkeypatch, dugme, onek):
    from src.ui.widgets import left_panel as lp

    monkeypatch.setattr(gb, "aktif_model_adlari", lambda: "")
    acilan = []
    monkeypatch.setattr(lp.QDesktopServices, "openUrl", lambda url: acilan.append(url.toString()) or True)
    _secim_yap(monkeypatch, lp, dugme)
    lp.LeftPanel().geri_bildirim_ac()
    assert len(acilan) == 1 and acilan[0].startswith(onek)
    assert gb.BILGI_BASLIGI in unquote(acilan[0])


def test_panel_vazgec_hicbir_sey_acmaz(qapp, monkeypatch):
    from src.ui.widgets import left_panel as lp

    monkeypatch.setattr(gb, "aktif_model_adlari", lambda: "")
    acilan = []
    monkeypatch.setattr(lp.QDesktopServices, "openUrl", lambda url: acilan.append(url) or True)
    _secim_yap(monkeypatch, lp, "Vazgeç")
    lp.LeftPanel().geri_bildirim_ac()
    assert acilan == []


def test_panel_ai_kapaliyken_model_sorulmaz(qapp, monkeypatch):
    from src.ui.widgets import left_panel as lp

    def sorulmamali():
        raise AssertionError("Ollama kapalıyken model sorgulanmamalı")

    monkeypatch.setattr(gb, "aktif_model_adlari", sorulmamali)
    panel = lp.LeftPanel()
    panel.set_ollama(lp.OLLAMA_DOWN, [])
    assert "kapalı (Ollama'ya ulaşılamıyor)" in panel.geri_bildirim_govdesi()


@pytest.mark.parametrize("dugme, acilir", [("Bilgileri Kopyala", True), ("E-posta Programım", False)])
def test_kopyala_ve_acilamayinca_panoya(qapp, monkeypatch, dugme, acilir):
    """“Bilgileri Kopyala” ya da seçilen yer AÇILAMAZSA bilgiler panoya kopyalanır."""
    from PyQt6.QtGui import QGuiApplication
    from src.ui.widgets import left_panel as lp

    QGuiApplication.clipboard().setText("")
    monkeypatch.setattr(gb, "aktif_model_adlari", lambda: "")
    monkeypatch.setattr(lp.QDesktopServices, "openUrl", lambda url: acilir)
    _secim_yap(monkeypatch, lp, dugme)
    lp.LeftPanel().geri_bildirim_ac()
    pano = QGuiApplication.clipboard().text()
    assert pano.startswith("Kime: enes.ozhan@outlook.com")
    assert gb.BILGI_BASLIGI in pano
