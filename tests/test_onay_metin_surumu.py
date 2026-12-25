"""GÖREV B2 — onay kaydı sorumluluk METNİNİN sürümüne de bağlı (`yasal_metin_surumu`).

Onay klasörü `tests/conftest.py` ile geçici dizindir; ayrıca her testte `tmp_path`'e alınır
(gerçek %LOCALAPPDATA%\\EKLE\\mcp_onay'a yazılmaz).
"""

from __future__ import annotations

import hashlib
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import pytest

from src import yasal_metinler
from src.mcp_server import onay

KIMLIK = "feedfacecafe0001"
SURUM = "aaaabbbbcccc"
ZAMAN = "2026-11-12T10:00:00"


@pytest.fixture(autouse=True)
def _onay_klasoru(tmp_path, monkeypatch):
    monkeypatch.setenv(onay.ONAY_KLASORU_DEGISKENI, str(tmp_path / "onay"))
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)


def test_surum_metnin_sha256_ilk_12_hanesi() -> None:
    beklenen = hashlib.sha256(yasal_metinler.SORUMLULUK_REDDI.encode("utf-8")).hexdigest()[:12]
    assert yasal_metinler.SORUMLULUK_SURUMU == beklenen and len(beklenen) == 12
    assert yasal_metinler.metin_surumu_hesapla("a") != yasal_metinler.metin_surumu_hesapla("b")


def test_yeni_onay_yasal_surumu_yazar_ve_gecerli(tmp_path) -> None:
    yol = onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    kayit = json.loads(yol.read_text(encoding="utf-8"))
    assert kayit["yasal_metin_surumu"] == yasal_metinler.SORUMLULUK_SURUMU
    d = onay.durum(KIMLIK, SURUM)
    assert d["onayli"] is True and d["onay_kaynagi"] == "dosya"
    assert d["yasal_metin_surumu"] == yasal_metinler.SORUMLULUK_SURUMU


def test_metin_degisince_onay_duser(monkeypatch) -> None:
    onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    monkeypatch.setattr(yasal_metinler, "SORUMLULUK_SURUMU", "yeni-metin-01")
    d = onay.durum(KIMLIK, SURUM)
    assert d["onayli"] is False and d["onay_kaynagi"] == "yasal_metin_degisti"
    # yeniden onay (yeni metinle) geçerli olur
    onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    assert onay.durum(KIMLIK, SURUM)["onayli"] is True


def test_eski_bicimli_kayit_hata_vermez_yeniden_onay_gerekir() -> None:
    """Yasal sürüm alanı olmayan, ESKİ imza biçimiyle imzalı kayıt okunur; yalnız yeniden onay istenir."""
    yol = onay.dosya_yolu(kimlik=KIMLIK)
    yol.parent.mkdir(parents=True, exist_ok=True)
    eski_imza = onay._imza(KIMLIK, SURUM, ZAMAN)                     # yasal=None: eski biçim
    yol.write_text(json.dumps({"dava_kimligi": KIMLIK, "metin_surumu": SURUM, "onayli": True,
                               "zaman": ZAMAN, "imza": eski_imza}), encoding="utf-8")
    d = onay.durum(KIMLIK, SURUM)
    assert d["onayli"] is False and d["onay_kaynagi"] == "yasal_metin_degisti"


def test_imza_yasal_alani_kapsar() -> None:
    """Kayıttaki yasal sürüm elle değiştirilirse imza bozulur (onay hiç sayılmaz); alan silinirse de onaysız kalır."""
    yol = onay.onay_ver(KIMLIK, SURUM, zaman=ZAMAN)
    kayit = json.loads(yol.read_text(encoding="utf-8"))
    sahte = dict(kayit, yasal_metin_surumu="baska-surum-1")
    yol.write_text(json.dumps(sahte), encoding="utf-8")
    assert onay.durum(KIMLIK, SURUM)["onay_kaynagi"] == "yok"      # imza geçersiz
    silinmis = {k: v for k, v in kayit.items() if k != "yasal_metin_surumu"}
    yol.write_text(json.dumps(silinmis), encoding="utf-8")
    d = onay.durum(KIMLIK, SURUM)
    assert d["onayli"] is False                                     # eski imza tutmaz (yeni imza yasal alanı içerir)
    yol.write_text(json.dumps(dict(kayit, yasal_metin_surumu=123)), encoding="utf-8")
    assert onay.durum(KIMLIK, SURUM)["onayli"] is False


def test_ortam_onayi_etkilenmez(monkeypatch) -> None:
    monkeypatch.setenv(onay.ONAY_ORTAM_DEGISKENI, KIMLIK)
    monkeypatch.setattr(yasal_metinler, "SORUMLULUK_SURUMU", "yeni-metin-02")
    d = onay.durum(KIMLIK, SURUM)
    assert d["onayli"] is True and d["onay_kaynagi"] == "ortam"


def test_metin_sabiti_gercekten_degisince_surum_degisir(monkeypatch) -> None:
    onceki = yasal_metinler.SORUMLULUK_SURUMU
    yeni = yasal_metinler.metin_surumu_hesapla(yasal_metinler.SORUMLULUK_REDDI + " ")
    assert yeni != onceki


def test_dialog_durum_metni_ayri_gosterir() -> None:
    pytest.importorskip("PyQt6")
    from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog

    metin = McpOnayDialog._durum_metni({"onayli": False, "onay_kaynagi": "yasal_metin_degisti"})
    assert metin == "Sorumluluk metni güncellendi; devam etmek için metni yeniden okuyup onaylamanız gerekir."
    assert metin != McpOnayDialog._durum_metni({"onayli": False, "onay_kaynagi": "surum_degisti"})
    assert metin != McpOnayDialog._durum_metni({"onayli": False, "onay_kaynagi": "yok"})


@pytest.fixture(scope="session")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_dialog_yasal_degisti_durumunda_onay_kutusu_gorunur(qapp) -> None:
    from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog

    d = McpOnayDialog({"onayli": False, "onay_kaynagi": "yasal_metin_degisti"}, "d.docx", 3)
    assert d.durum_etiketi.text() == yasal_metinler.YASAL_METIN_DEGISTI
    assert not d.kutu.isHidden() and not d.onayla_btn.isHidden() and d.geri_cek_btn.isHidden()


def test_mcp_araci_durum_metni(tmp_path, monkeypatch) -> None:
    """veri_gonderme_onayi_iste: metin değişmişse onay_kaynagi + açık Türkçe mesaj; metinler gönderilmez."""
    from scripts.sentetik import dilekce as dk
    from src.session import CaseSession
    from tests._session_yardim import klasor_yaz
    from tests.test_mcp_okuma import arac_json, sunucu_kur

    pet = dk.write_docx(["Kira bedeli ödenmiştir (EK-1)."], tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    sunucu = sunucu_kur(oturum)
    arac_json(sunucu, "dava_ac", {"dilekce": str(pet), "klasor": str(klasor_yaz(tmp_path)),
                                  "cikti": str(tmp_path / "cikti")})
    motor = oturum.engine
    onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder), onay.metin_surumu(oturum))
    assert arac_json(sunucu, "veri_gonderme_onayi_iste")["onayli"] is True
    monkeypatch.setattr(yasal_metinler, "SORUMLULUK_SURUMU", "yeni-metin-03")
    d = arac_json(sunucu, "veri_gonderme_onayi_iste")
    assert d["onayli"] is False and d["onay_gerekli"] is True and d["onay_kaynagi"] == "yasal_metin_degisti"
    assert d["mesaj"] == yasal_metinler.YASAL_METIN_DEGISTI
    assert "dava_kimligi" not in d
