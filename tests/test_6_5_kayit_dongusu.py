"""İstemci kaydı yaşam döngüsü.

SIRA5E / E2. Yalnız yapay profil (tmp) kullanılır: `APPDATA`, `USERPROFILE`, `LOCALAPPDATA`, `HOME`
tmp'ye yönlendirilir; `src.plat._ZORLA` ile platform dalı sabitlenir. Gerçek kullanıcı profiline
dokunulmaz.

Kapsam:
  (a) `--mcp-istemci-kur hepsi` → 4 dosyada `ekle` girdisi; önceden var olan `baska` girdisi durur.
  (b) Kurulu (donmuş) uygulama benzetimi: Windows'ta `EKLE-mcp.exe`, Mac'te tek ikili + `--mcp`;
      yolda sürüm numarası deseni yok.
  (c) `--mcp-istemci-onar`: elle bozulan Claude kaydı güncellenir; Cursor'a dokunulmaz.
  (d) `--mcp-istemci-kaldir hepsi` → hiçbir dosyada `ekle` yok, `baska` duruyor; ikinci kaldırma
      değişiklik yapmaz ve 0 döner.
  (e) Her dosyada `*.ekle-yedek-*` sayısı ≤ 3.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from src.main import istemci_komutu_calistir
from src.mcp_server import istemciler, kayit

KIMLIKLER = ("claude_desktop", "cursor", "vscode", "gemini_cli")


# --------------------------------------------------------------------------- #
# Yapay profil
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def _izole_ortam(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ayar/onay klasörleri ve platform dalı: yalnız yapay, Windows dalı sabit."""
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))
    monkeypatch.setattr("src.plat._ZORLA", "windows")


@pytest.fixture()
def profil(tmp_path: Path) -> tuple[dict, dict]:
    """4 istemcinin ayar dosyasını `baska` girdisiyle kurar: (ortam, {kimlik: dosya})."""
    ev = tmp_path / "ev"
    appdata = tmp_path / "appdata"
    local = tmp_path / "local"
    local.mkdir(parents=True, exist_ok=True)
    dosyalar: dict[str, Path] = {}
    for kimlik in KIMLIKLER:
        ist = istemciler.istemci(kimlik)
        if ist.taban == "UYGULAMA_VERISI":
            kok = appdata
        else:
            kok = ev
        yol = kok.joinpath(*ist.goreli_klasor) / ist.dosya_adi
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(json.dumps({ist.kok_anahtar: {"baska": {"command": "baska-arac"}}},
                                  ensure_ascii=False), encoding="utf-8")
        dosyalar[kimlik] = yol
    ortam = {
        "APPDATA": str(appdata),
        "USERPROFILE": str(ev),
        "LOCALAPPDATA": str(local),
        "HOME": str(ev),
    }
    return ortam, dosyalar


def _oku(kimlik: str, yol: Path) -> dict:
    """Ayar dosyasını JSON olarak okur (kök anahtar doğrulanır)."""
    veri = json.loads(yol.read_text(encoding="utf-8"))
    assert isinstance(veri, dict)
    return veri


def _kok_girdiler(kimlik: str, veri: dict) -> dict:
    """İstemcinin kök anahtarındaki (mcpServers / servers) sunucu girdileri."""
    return veri.get(istemciler.istemci(kimlik).kok_anahtar, {})


def _sunucu_girdileri(kimlik: str, yol: Path) -> dict:
    return _kok_girdiler(kimlik, _oku(kimlik, yol))


def _yedek_sayisi(yol: Path) -> int:
    """Bir ayar dosyası için alınmış yedek sayısı (`*.ekle-yedek-*`)."""
    return len(list(yol.parent.glob(yol.name + istemciler.YEDEK_EKI + "*")))


def _kur(profil) -> int:
    ortam, _ = profil
    return istemci_komutu_calistir(["--mcp-istemci-kur", "hepsi"], ortam)


# --------------------------------------------------------------------------- #
# (a) Kur — hepsi
# --------------------------------------------------------------------------- #


def test_a_kur_hepsi_dort_dosya_ve_baska_korunur(profil) -> None:
    """`--mcp-istemci-kur hepsi` → 0; 4 dosyada `ekle`; `baska` girdisi duruyor."""
    ortam, dosyalar = profil
    assert _kur(profil) == 0

    for kimlik, yol in dosyalar.items():
        girdiler = _sunucu_girdileri(kimlik, yol)
        assert "ekle" in girdiler, f"{kimlik}: ekle girdisi yok"
        assert "baska" in girdiler, f"{kimlik}: önceden var olan girdi silinmiş"
        tanim = girdiler["ekle"]
        assert tanim.get("command") or tanim.get("url"), f"{kimlik}: çalıştırma bilgisi yok"

    # `hepsi` yalnız kurulu (klasörü olan) istemcilere uygulanır
    kurulu = {d["kimlik"] for d in istemciler.algila(ortam) if d["kurulu"]}
    assert kurulu == set(KIMLIKLER)


# --------------------------------------------------------------------------- #
# (b) Kurulu uygulama tanımı (Windows / Mac)
# --------------------------------------------------------------------------- #


def test_b_kurulu_uygulama_tanimi_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Donmuş Windows: komut ana exe'nin yanındaki `EKLE-mcp.exe`, args `--mcp`, sürüm yok."""
    exe = tmp_path / "Programs" / "EKLE" / "EKLE.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

    tanim = kayit.istemci_tanimi("stdio")
    assert tanim["command"].endswith("EKLE-mcp.exe")
    assert Path(tanim["command"]).parent == exe.parent
    assert tanim["args"] == ["--mcp"]
    assert not re.search(r"\d+\.\d+", tanim["command"]), "yolda sürüm numarası var"


def test_b_kurulu_uygulama_tanimi_mac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Donmuş Mac: tek ikili (ikinci exe yok), args `--mcp`."""
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    mac_exe = tmp_path / "EKLE.app" / "Contents" / "MacOS" / "EKLE"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(mac_exe))

    tanim = kayit.istemci_tanimi("stdio")
    assert tanim["command"] == str(sys.executable)
    assert Path(tanim["command"]).name == "EKLE"      # ikinci exe eklenmiyor
    assert tanim["args"] == ["--mcp"]


# --------------------------------------------------------------------------- #
# (c) Onar — eski kayıt güncellenir, diğer istemcilere dokunulmaz
# --------------------------------------------------------------------------- #


def test_c_onar_eski_claude_kaydini_gunceller(profil) -> None:
    """Elle bozulan Claude kaydı `--mcp-istemci-onar` ile güncellenir; Cursor değişmez."""
    ortam, dosyalar = profil
    assert _kur(profil) == 0

    claude_yolu = dosyalar["claude_desktop"]
    veri = _oku("claude_desktop", claude_yolu)
    veri["mcpServers"]["ekle"]["command"] = "C:/Eski/EKLE-mcp.exe"
    veri["mcpServers"]["ekle"]["args"] = ["--eski"]
    claude_yolu.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    cursor_once = dosyalar["cursor"].read_bytes()

    assert istemci_komutu_calistir(["--mcp-istemci-onar"], ortam) == 0

    guncel = kayit.istemci_tanimi("stdio")
    girdiler = _sunucu_girdileri("claude_desktop", claude_yolu)
    assert girdiler["ekle"]["command"] == guncel["command"]
    assert girdiler["ekle"]["args"] == guncel["args"]
    assert "C:/Eski" not in girdiler["ekle"]["command"]
    assert "baska" in girdiler

    assert dosyalar["cursor"].read_bytes() == cursor_once, "Cursor dosyasına dokunulmuş"


# --------------------------------------------------------------------------- #
# (d) Kaldır — hepsi
# --------------------------------------------------------------------------- #


def test_d_kaldir_hepsi_ve_ikinci_kaldirma_degisiklik_yapmaz(profil) -> None:
    """`--mcp-istemci-kaldir hepsi` → `ekle` yok, `baska` duruyor; ikinci çağrı 0 ve değişiklik yok."""
    _, dosyalar = profil
    assert _kur(profil) == 0
    assert istemci_komutu_calistir(["--mcp-istemci-kaldir", "hepsi"], profil[0]) == 0

    for kimlik, yol in dosyalar.items():
        girdiler = _sunucu_girdileri(kimlik, yol)
        assert "ekle" not in girdiler, f"{kimlik}: ekle girdisi silinmemiş"
        assert "baska" in girdiler, f"{kimlik}: önceden var olan girdi silinmiş"

    onceki = {kimlik: yol.read_bytes() for kimlik, yol in dosyalar.items()}
    assert istemci_komutu_calistir(["--mcp-istemci-kaldir", "hepsi"], profil[0]) == 0
    for kimlik, yol in dosyalar.items():
        assert yol.read_bytes() == onceki[kimlik], f"{kimlik}: gereksiz yazma"


# --------------------------------------------------------------------------- #
# (e) Yedek sayısı
# --------------------------------------------------------------------------- #


def test_e_yedek_sayisi_ucten_fazla_degil(profil, monkeypatch: pytest.MonkeyPatch) -> None:
    """Kur → onar → kaldır zinciri sonunda her dosyada en çok 3 yedek olur."""
    ortam, dosyalar = profil
    # Yedek adı saniye çözünürlüklü: art arda yazmalar aynı ada düşebilir; sayaç üst sınırı denetler.
    assert _kur(profil) == 0
    assert istemci_komutu_calistir(["--mcp-istemci-onar"], ortam) == 0
    assert istemci_komutu_calistir(["--mcp-istemci-kaldir", "hepsi"], ortam) == 0

    for kimlik, yol in dosyalar.items():
        assert _yedek_sayisi(yol) <= 3, f"{kimlik}: çok fazla yedek"
