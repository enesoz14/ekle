"""Kurulum komut satırı testleri (SIRA5B B2): `src.main` istemci seçenekleri.

Sahte (tmp_path) profil klasöründe çalışır; arayüz açılmaz, PyQt6 yüklenmez.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src import main
from src.mcp_server import istemciler, kayit

PROJE_KOK = Path(__file__).resolve().parents[1]
KORUMA_DIZIN = PROJE_KOK / "tools" / "_koruma"


def alt_surec_ortami() -> dict[str, str]:
    """Alt süreç ortamı: proje kökü `sys.path`te olsun (geliştirme koruma kancası varsa o da)."""
    yollar = [str(PROJE_KOK)]
    if KORUMA_DIZIN.is_dir():
        # Geliştirme aracı koruması, koruma kancasız python başlatmayı reddeder.
        yollar.insert(0, str(KORUMA_DIZIN))
    return {"PYTHONPATH": os.pathsep.join(yollar)}


@pytest.fixture()
def sahte(tmp_path, monkeypatch):
    """Windows dalı sabitlenmiş sahte profil: Claude + Cursor klasörleri."""
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    appdata = tmp_path / "AppData" / "Roaming"
    ev = tmp_path / "Ev"
    (appdata / "Claude").mkdir(parents=True)
    (ev / ".cursor").mkdir(parents=True)
    yerel = tmp_path / "AppData" / "Local"          # gerçek MSIX paketlerini (Packages) görmesin
    yerel.mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(yerel))
    monkeypatch.setenv("USERPROFILE", str(ev))
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    # Claude dosyası: başka kayıt ve üst düzey anahtar korunmalı
    (appdata / "Claude" / "claude_desktop_config.json").write_text(
        json.dumps({"mcpServers": {"baska": {"command": "y"}}, "preferences": {"tema": "koyu"}}),
        encoding="utf-8")
    return {"APPDATA": str(appdata), "LOCALAPPDATA": str(yerel), "USERPROFILE": str(ev)}


def _claude(sahte):
    return Path(sahte["APPDATA"]) / "Claude" / "claude_desktop_config.json"


def _cursor(sahte):
    return Path(sahte["USERPROFILE"]) / ".cursor" / "mcp.json"


def test_listele_json_dort_oge(sahte, capsys):
    """`--mcp-istemci-listele` altı istemciyi JSON olarak yazar."""
    kod = main.istemci_komutu_calistir(["--mcp-istemci-listele"])
    assert kod == 0
    veri = json.loads(capsys.readouterr().out)
    assert len(veri) == 6
    assert {d["kimlik"] for d in veri} == {"claude_desktop", "cursor", "vscode", "gemini_cli",
                                         "codex", "antigravity"}


def test_kur_hepsi_iki_dosya(sahte, capsys):
    """`kur hepsi` algılanan iki istemciye de `ekle` kaydı yazar."""
    kod = main.istemci_komutu_calistir(["--mcp-istemci-kur", "hepsi"])
    capsys.readouterr()
    assert kod == 0
    for yol in (_claude(sahte), _cursor(sahte)):
        veri = json.loads(yol.read_text(encoding="utf-8"))
        assert veri["mcpServers"]["ekle"] == kayit.istemci_tanimi("stdio")
    claude = json.loads(_claude(sahte).read_text(encoding="utf-8"))
    assert claude["mcpServers"]["baska"] == {"command": "y"}
    assert claude["preferences"] == {"tema": "koyu"}


def test_kaldir_hepsi_ekle_siler_digerleri_kalir(sahte, capsys):
    """`kaldir hepsi` sonrası `ekle` yok; başka girdiler duruyor (değişiklik yok = başarı)."""
    assert main.istemci_komutu_calistir(["--mcp-istemci-kur", "hepsi"]) == 0
    capsys.readouterr()
    assert main.istemci_komutu_calistir(["--mcp-istemci-kaldir", "hepsi"]) == 0
    capsys.readouterr()
    for yol in (_claude(sahte), _cursor(sahte)):
        veri = json.loads(yol.read_text(encoding="utf-8"))
        assert kayit.SUNUCU_ADI not in veri["mcpServers"]
    claude = json.loads(_claude(sahte).read_text(encoding="utf-8"))
    assert claude["mcpServers"]["baska"] == {"command": "y"}
    # ikinci kaldırma "değişiklik yok" sayılır, hata değildir
    assert main.istemci_komutu_calistir(["--mcp-istemci-kaldir", "hepsi"]) == 0


def test_bilinmeyen_kimlik_iki_doner_dosya_degismez(sahte, capsys):
    """Bilinmeyen kimlikte hiçbir dosyaya yazılmaz ve dönüş kodu 2'dir."""
    onceki = _claude(sahte).read_bytes()
    kod = main.istemci_komutu_calistir(["--mcp-istemci-kur", "claude_desktop,yok_boyle"])
    cikti = capsys.readouterr().out
    assert kod == 2
    assert "yok_boyle" in cikti
    assert _claude(sahte).read_bytes() == onceki
    assert _cursor(sahte).exists() is False


def test_deger_eksikse_iki_doner(capsys):
    """Değer verilmezse Türkçe ileti ve dönüş kodu 2."""
    assert main.istemci_komutu_calistir(["--mcp-istemci-kur"]) == 2
    assert "değer" in capsys.readouterr().out.lower()


def test_mcp_onekiyle_de_calisir(sahte, capsys):
    """`EKLE-mcp.exe` önüne `--mcp` eklense de kurulum komutu çalışır."""
    assert main.istemci_komutu(["--mcp", "--mcp-istemci-listele"]) == "--mcp-istemci-listele"
    assert main.istemci_komutu_calistir(["--mcp", "--mcp-istemci-listele"]) == 0
    veri = json.loads(capsys.readouterr().out)
    assert len(veri) == 6


def test_onar_komutu(sahte, capsys):
    """`--mcp-istemci-onar` eski kaydı günceller ve 0 döner."""
    _claude(sahte).write_text(json.dumps({"mcpServers": {"ekle": {"command": "C:/Eski/x.exe"}}}),
                              encoding="utf-8")
    assert main.istemci_komutu_calistir(["--mcp-istemci-onar"]) == 0
    veri = json.loads(_claude(sahte).read_text(encoding="utf-8"))
    assert veri["mcpServers"]["ekle"] == kayit.istemci_tanimi("stdio")


def test_main_istemci_komutu_pyqt_yuklemez(sahte):
    """`main([...])` kurulum komutunu çalıştırır, PyQt6 yüklenmez (ayrı süreç)."""
    kod = (
        "import io, sys\n"
        "import src.plat\n"
        "src.plat._ZORLA = 'windows'\n"
        "from src import main\n"
        "tampon = io.StringIO()\n"
        "gercek = sys.stdout\n"
        "sys.stdout = tampon\n"
        "try:\n"
        "    rc = main.main(['--mcp-istemci-listele'])\n"
        "finally:\n"
        "    sys.stdout = gercek\n"
        "print('PyQt6' in sys.modules)\n"
        "print(rc)\n"
    )
    ortam = {**os.environ, **sahte, **alt_surec_ortami(),
             "EKLE_AYAR_KLASORU": str(Path(sahte["APPDATA"]).parent.parent / "ayar")}
    sonuc = subprocess.run([sys.executable, "-c", kod], cwd=str(PROJE_KOK), env=ortam,
                           capture_output=True, text=True, timeout=180)
    assert sonuc.returncode == 0, sonuc.stderr
    satirlar = sonuc.stdout.split()
    assert satirlar[0] == "False", f"Kurulum komutu PyQt6 yükledi: {sonuc.stdout}"
    assert satirlar[1] == "0", f"Kurulum komutu başarısız: {sonuc.stdout}"


def test_istemciler_algila_sahte_profilde_iki_kurulu(sahte):
    """Denetim: sahte profilde Claude ve Cursor kurulu görünür (testin kendisi için)."""
    veri = istemciler.algila()
    kurulu = {d["kimlik"] for d in veri if d["kurulu"]}
    assert kurulu == {"claude_desktop", "cursor"}
