"""S2 — bağımsız onay penceresi: `--mcp-onay-penceresi` komut satırı ve `onay_penceresini_ac` aracı.

Alt süreç SAHTE (hiçbir gerçek pencere açılmaz); onay kayıtları geçici klasöre yazılır
(`EKLE_MCP_ONAY_KLASORU`). Araç onay VERMEZ; onayı yalnız masaüstü penceresi yazar.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
from pathlib import Path

import pytest

from src import main
from src.mcp_server import araclar, onay
from src.session import CaseSession
from tests._session_yardim import dava_kur
from tests.test_mcp_okuma import arac_cagir, arac_hatasi, arac_json, sunucu_kur

KIMLIK = "0123456789abcdef"
SURUM = "0123456789ab"


@pytest.fixture(autouse=True)
def _yalit(tmp_path, monkeypatch):
    onay_klasoru = tmp_path / "onay_kayit"
    onay_klasoru.mkdir()
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(onay_klasoru))
    monkeypatch.delenv("EKLE_MCP_ONAY", raising=False)
    monkeypatch.setitem(araclar._ONAY_PENCERESI_SON, "zaman", 0.0)


# ------------------------------------------------------------------ komut satırı ayrıştırma
def test_secenek_algilanir():
    assert main.onay_penceresi_isteniyor(["--mcp-onay-penceresi", "--kimlik", KIMLIK]) is True
    assert main.onay_penceresi_isteniyor(["--mcp"]) is False


def test_argumanlar_ayristirilir():
    ay = main.onay_penceresi_argumanlari(
        ["--mcp-onay-penceresi", "--kimlik", KIMLIK, "--surum", SURUM, "--ozet", "Dilekçe A.docx · 12 belge"])
    assert ay == (KIMLIK, SURUM, "Dilekçe A.docx", 12)


@pytest.mark.parametrize("kotu", [
    ["--kimlik", "kisa", "--surum", SURUM, "--ozet", "a · 1 belge"],
    ["--kimlik", KIMLIK, "--surum", "ZZZZZZZZZZZZ", "--ozet", "a · 1 belge"],
    ["--kimlik", KIMLIK, "--ozet", "a · 1 belge"],
    [],
])
def test_hatali_argumanlar_none(kotu):
    assert main.onay_penceresi_argumanlari(["--mcp-onay-penceresi", *kotu]) is None


def test_hatali_argumanla_pencere_acilmaz(capsys):
    assert main.onay_penceresi_calistir(["--mcp-onay-penceresi", "--kimlik", "x"]) == 2
    assert "gerekli" in capsys.readouterr().out


class _SahteDialog:
    secim_degeri = None

    def __init__(self, durum, ad, belge_sayisi, parent=None):
        self.durum, self.ad, self.belge_sayisi = durum, ad, belge_sayisi
        self.secim = type(self).secim_degeri

    def exec(self):
        return 0


def _arg():
    return ["--mcp-onay-penceresi", "--kimlik", KIMLIK, "--surum", SURUM, "--ozet", "d.docx · 3 belge"]


def test_onayla_secimi_kaydi_yazar():
    _SahteDialog.secim_degeri = "onayla"
    assert main.onay_penceresi_calistir(_arg(), dialog_sinifi=_SahteDialog) == 0
    assert onay.durum(KIMLIK, SURUM)["onayli"] is True


def test_geri_cek_secimi_kaydi_siler():
    onay.onay_ver(KIMLIK, SURUM)
    _SahteDialog.secim_degeri = "geri_cek"
    assert main.onay_penceresi_calistir(_arg(), dialog_sinifi=_SahteDialog) == 0
    assert onay.durum(KIMLIK, SURUM)["onayli"] is False


def test_pencere_kapatilirsa_hicbir_sey_yazilmaz():
    _SahteDialog.secim_degeri = None
    assert main.onay_penceresi_calistir(_arg(), dialog_sinifi=_SahteDialog) == 0
    assert onay.durum(KIMLIK, SURUM)["onayli"] is False


# ------------------------------------------------------------------ araç
def _hazir(tmp_path: Path, tara: bool = True):
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    sunucu = sunucu_kur(oturum)
    arac_json(sunucu, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor),
                                   "cikti": str(tmp_path / "cikti")})
    if tara:
        arac_json(sunucu, "dilekce_analiz")
        arac_json(sunucu, "kararlari_tamamla", {"onayla": True})
        arac_json(sunucu, "klasor_tara")
    return sunucu, oturum


class _SahtePopen:
    cagrilar: list = []

    def __init__(self, komut, **kw):
        type(self).cagrilar.append((list(komut), kw))


@pytest.fixture()
def popen(monkeypatch):
    _SahtePopen.cagrilar = []
    monkeypatch.setattr(araclar.subprocess, "Popen", _SahtePopen)
    return _SahtePopen


def test_arac_parametresizdir(tmp_path):
    sunucu, _ = _hazir(tmp_path, tara=False)
    arac = next(t for t in sunucu._tool_manager.list_tools() if t.name == "onay_penceresini_ac")
    assert arac.parameters.get("properties", {}) == {}, "istemci hiçbir değer veremez"


def test_dava_yoksa_hata(tmp_path):
    sunucu = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    assert "dava_ac" in arac_hatasi(sunucu, "onay_penceresini_ac")


def test_tarama_yoksa_hata(tmp_path, popen):
    sunucu, _ = _hazir(tmp_path, tara=False)
    assert "klasor_tara" in arac_hatasi(sunucu, "onay_penceresini_ac")
    assert popen.cagrilar == []


def test_pencere_acilir_komut_sunucuda_hesaplanir(tmp_path, popen):
    sunucu, oturum = _hazir(tmp_path)
    cikti = arac_json(sunucu, "onay_penceresini_ac")
    assert cikti["pencere_acildi"] is True
    assert set(cikti) == {"pencere_acildi", "mesaj"}
    # KUSUR-39: çıktıda kimlik/yol yok
    metin = json.dumps(cikti, ensure_ascii=False)
    kimlik = onay.dava_kimligi(oturum.engine.petition, oturum.engine.client_folder)
    assert kimlik not in metin and str(tmp_path) not in metin
    komut, kw = popen.cagrilar[0]
    assert "--mcp-onay-penceresi" in komut
    assert komut[komut.index("--kimlik") + 1] == kimlik
    assert komut[komut.index("--surum") + 1] == onay.metin_surumu(oturum)
    assert "belge" in komut[komut.index("--ozet") + 1]
    assert "creationflags" in kw


def test_arac_onay_vermez(tmp_path, popen):
    sunucu, oturum = _hazir(tmp_path)
    arac_json(sunucu, "onay_penceresini_ac")
    kimlik = onay.dava_kimligi(oturum.engine.petition, oturum.engine.client_folder)
    assert onay.durum(kimlik, onay.metin_surumu(oturum))["onayli"] is False


def test_hiz_siniri_ikinci_cagri_pencere_acmaz(tmp_path, popen):
    sunucu, _ = _hazir(tmp_path)
    assert arac_json(sunucu, "onay_penceresini_ac")["pencere_acildi"] is True
    ikinci = arac_json(sunucu, "onay_penceresini_ac")
    assert ikinci["pencere_acildi"] is False
    assert len(popen.cagrilar) == 1


def test_baslatma_hatasi_nazik_doner(tmp_path, monkeypatch):
    def patla(*a, **k):
        raise OSError("yok")
    monkeypatch.setattr(araclar.subprocess, "Popen", patla)
    sunucu, _ = _hazir(tmp_path)
    cikti = arac_json(sunucu, "onay_penceresini_ac")
    assert cikti["pencere_acildi"] is False and "MCP veri onayı" in cikti["mesaj"]


def test_paketli_surumde_masaustu_exe(monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setattr(araclar.sys, "frozen", True, raising=False)
    monkeypatch.setattr(araclar.sys, "executable", r"C:\Kurulum\EKLE-mcp.exe")
    komut, cwd = araclar._onay_penceresi_komutu(KIMLIK, SURUM, "d · 1 belge")
    assert komut[0].lower().endswith("ekle.exe") and "mcp" not in komut[0].lower()
    assert cwd is None
