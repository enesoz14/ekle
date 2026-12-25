"""`--yz-model-tercihi kucuk|buyuk` komut satırı ve yeni ayar anahtarları (arayüz/PyQt6 açılmaz)."""
from __future__ import annotations

import json

import pytest

from src import ayarlar, main


@pytest.fixture(autouse=True)
def ayar_klasoru(tmp_path, monkeypatch):
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path / "ayar"))
    return tmp_path / "ayar"


def test_varsayilanlar():
    v = ayarlar.oku()
    assert v["yz_buyuk_model"] is False
    assert v["yz_indirme_onaylandi"] is False


def test_buyuk_ve_kucuk_yazilir(ayar_klasoru, capsys):
    assert main.yz_model_tercihi_calistir(["--yz-model-tercihi", "buyuk"]) == 0
    assert json.loads((ayar_klasoru / "ayarlar.json").read_text(encoding="utf-8")) == {"yz_buyuk_model": True}
    assert ayarlar.oku()["yz_buyuk_model"] is True
    assert main.yz_model_tercihi_calistir(["--yz-model-tercihi", "kucuk"]) == 0
    assert ayarlar.oku()["yz_buyuk_model"] is False


def test_baska_ayarlar_korunur(ayar_klasoru):
    ayarlar.yaz("yz_indirme_onaylandi", True)
    assert main.yz_model_tercihi_calistir(["--yz-model-tercihi", "buyuk"]) == 0
    veri = ayarlar.oku()
    assert veri["yz_indirme_onaylandi"] is True and veri["yz_buyuk_model"] is True


@pytest.mark.parametrize("argv", [
    ["--yz-model-tercihi"],
    ["--yz-model-tercihi", "orta"],
    ["--yz-model-tercihi", ""],
    ["--yz-model-tercihi", "--baska"],
])
def test_gecersiz_veya_eksik_deger_2_doner_ve_yazmaz(argv, ayar_klasoru, capsys):
    assert main.yz_model_tercihi_calistir(argv) == 2
    assert not (ayar_klasoru / "ayarlar.json").exists()
    assert "kucuk" in capsys.readouterr().out


def test_buyuk_kucuk_harf_duyarsiz():
    assert main.yz_model_tercihi_calistir(["--yz-model-tercihi", "BUYUK"]) == 0
    assert ayarlar.oku()["yz_buyuk_model"] is True


def test_main_arayuz_acmadan_cikar_pyqt_yuklenmez(ayar_klasoru):
    """`main([...])` seçeneği QApplication'dan ÖNCE işler: PyQt6 yüklenmez, çıkış 0/2 (ayrı süreç)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    kok = Path(__file__).resolve().parents[1]
    kod = "; ".join([
        "import sys",
        "from src import main",
        "a = main.main(['--yz-model-tercihi', 'buyuk'])",
        "b = main.main(['--yz-model-tercihi', 'x'])",
        "print('PyQt6' in sys.modules, a, b)",
    ])
    ortam = {**os.environ, "EKLE_AYAR_KLASORU": str(ayar_klasoru)}
    koruma = kok / "tools" / "_koruma"
    ortam["PYTHONPATH"] = os.pathsep.join(
        ([str(koruma)] if koruma.is_dir() else []) + [str(kok)])
    sonuc = subprocess.run([sys.executable, "-c", kod], cwd=str(kok), env=ortam,
                           capture_output=True, text=True, timeout=180)
    assert sonuc.returncode == 0, sonuc.stderr
    assert sonuc.stdout.split()[-3:] == ["False", "0", "2"], sonuc.stdout
    assert ayarlar.oku()["yz_buyuk_model"] is True
