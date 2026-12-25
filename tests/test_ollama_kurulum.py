"""Mac'te "İndir ve kur" ve Ollama sonradan belirince kapat-aç gerekmeden devam etme (24.12.2026)."""

from __future__ import annotations

import hashlib
import io
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import ayarlar, main, plat, updater  # noqa: E402
from src.ai_local import ollama_kurucu  # noqa: E402
from src.plat import yollar  # noqa: E402
from src.ui import main_window as mw  # noqa: E402
from src.ui.workers import OLLAMA_DOWN, OLLAMA_PARTIAL  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def pencere(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setattr(mw.QDesktopServices, "openUrl", lambda url: None)
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    w = mw.MainWindow(poll_ollama=False)
    w.denetimler = []
    monkeypatch.setattr(w, "_yz_denetle", lambda: w.denetimler.append(1))
    yield w
    w.close()
    w.deleteLater()
    qapp.processEvents()


# ------------------------------------------------------------- sonradan belirme (kapat-aç gerekmez)
def test_sonradan_acilan_ollama_denetimi_yeniletir(pencere, monkeypatch):
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: False)
    monkeypatch.setattr(pencere, "_mac_ollama_soru", lambda: "")
    pencere._acilis_denetimi_bitti(False, [])
    pencere._yz_sunucu_yoklandi(OLLAMA_DOWN, [])
    assert pencere.denetimler == []
    pencere._yz_sunucu_yoklandi(OLLAMA_PARTIAL, ["bge-m3"])
    pencere._yz_sunucu_yoklandi(OLLAMA_PARTIAL, ["bge-m3"])
    assert pencere.denetimler == [1]


def test_kurulup_acilmamis_ollama_en_cok_uc_kez_baslatilir(pencere, monkeypatch):
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: True)
    for _ in range(6):
        pencere._yz_sunucu_bekleniyor = True
        pencere._yz_sunucu_yoklandi(OLLAMA_DOWN, [])
    assert len(pencere.denetimler) == 3


def test_oneri_oturumda_bir_kez(pencere, monkeypatch):
    soruldu = []
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: False)
    monkeypatch.setattr(pencere, "_mac_ollama_soru", lambda: soruldu.append(1) or "")
    pencere._acilis_denetimi_bitti(False, [])
    pencere._acilis_denetimi_bitti(False, [])
    assert soruldu == [1]


@pytest.mark.parametrize("secim, kurma, onay", [("kur", [1], True), ("sayfa", [], True), ("", [], False)])
def test_secime_gore_kurma_ve_onay(pencere, monkeypatch, secim, kurma, onay):
    baslatildi = []
    monkeypatch.setattr(yollar, "ollama_kurulu_mu", lambda: False)
    monkeypatch.setattr(pencere, "_mac_ollama_soru", lambda: secim)
    monkeypatch.setattr(pencere, "_ollama_kurmayi_baslat", lambda: baslatildi.append(1))
    pencere._mac_ollama_oner()
    assert baslatildi == kurma
    assert ayarlar.oku().get("yz_indirme_onaylandi") is onay


def test_kurulamayinca_yeniden_dene_ollamayi_kurar(pencere, monkeypatch):
    baslatildi = []
    monkeypatch.setattr(pencere, "_ollama_kurmayi_baslat", lambda: baslatildi.append(1))
    pencere._ollama_kurma_bitti(False, "Ollama kurulamadı.")
    assert pencere.left._indirme_hatasi
    pencere._yz_yeniden_dene()
    assert baslatildi == [1]


def test_iptal_hata_gostermez(pencere):
    pencere._ollama_kurma_bitti(False, "")
    assert not pencere.left._indirme_hatasi and pencere.denetimler == []


def test_kurulunca_denetim_baslar_ve_ilerleme_gorunur(pencere):
    pencere._ollama_ilerledi(50, 100)
    assert "%50" in pencere.left.ollama_label.text()
    pencere._ollama_kurma_bitti(True, "")
    assert pencere.denetimler == [1] and pencere.left._indirme_durumu is None


# ------------------------------------------------------------- kurucu
@pytest.fixture
def sahte_kurulum(monkeypatch, tmp_path):
    """İndirme ve Mac araçları taklit edilir; ``imza_gecerli`` False ise codesign reddeder."""
    durum = {"imza_gecerli": True, "indirildi": 0, "hedef": tmp_path / "Uygulamalar"}

    def indir(url, sha256, ad, progress=None, cancelled=lambda: False):
        assert url == ollama_kurucu.MAC_ADRESI and sha256 == ollama_kurucu.MAC_SHA256
        durum["indirildi"] += 1
        klasor = tmp_path / "gecici"
        klasor.mkdir()
        (klasor / ad).write_bytes(b"zip")
        return klasor / ad

    def calistir(komut, hata):
        if komut[0].endswith("codesign"):
            if not durum["imza_gecerli"]:
                raise RuntimeError(hata)
        elif "-x" in komut:
            (Path(komut[-1]) / "Ollama.app").mkdir(parents=True)
        else:
            Path(komut[-1]).mkdir()

    monkeypatch.setattr(updater, "dosya_indir", indir)
    monkeypatch.setattr(ollama_kurucu, "_calistir", calistir)
    monkeypatch.setattr(ollama_kurucu, "hedef_klasorler", lambda: [durum["hedef"]])
    durum["gecici"] = tmp_path / "gecici"
    return durum


def test_mac_kur_kurar_ve_gecici_klasoru_siler(sahte_kurulum):
    assert ollama_kurucu.mac_kur() == sahte_kurulum["hedef"] / "Ollama.app"
    assert not sahte_kurulum["gecici"].exists()


def test_imzasi_gecersiz_dosya_kurulmaz(sahte_kurulum):
    sahte_kurulum["imza_gecerli"] = False
    with pytest.raises(RuntimeError, match="imzası"):
        ollama_kurucu.mac_kur()
    assert not (sahte_kurulum["hedef"] / "Ollama.app").exists() and not sahte_kurulum["gecici"].exists()


def test_var_olan_uygulamanin_uzerine_yazilmaz(sahte_kurulum):
    (sahte_kurulum["hedef"] / "Ollama.app").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="zaten var"):
        ollama_kurucu.mac_kur()
    assert sahte_kurulum["indirildi"] == 0


# ------------------------------------------------------------- indirme ve seçenek
class _Yanit(io.BytesIO):
    headers = {"Content-Length": "3"}


@pytest.mark.parametrize("ozet, gecerli", [(hashlib.sha256(b"abc").hexdigest(), True), ("0" * 64, False)])
def test_dosya_indir_ozeti_denetler(monkeypatch, tmp_path, ozet, gecerli):
    monkeypatch.setattr(updater.tempfile, "mkdtemp", lambda prefix: str((tmp_path / "i").mkdir() or tmp_path / "i"))
    monkeypatch.setattr(updater, "_get", lambda url: _Yanit(b"abc"))
    if gecerli:
        assert updater.dosya_indir("https://x/y", ozet, "a.zip").read_bytes() == b"abc"
    else:
        with pytest.raises(RuntimeError):
            updater.dosya_indir("https://x/y", ozet, "a.zip")
        assert not (tmp_path / "i").exists()


def test_ollama_kur_secenegi_mac_disinda_calismaz(monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "windows")
    assert main.ollama_kur_calistir() == 2
