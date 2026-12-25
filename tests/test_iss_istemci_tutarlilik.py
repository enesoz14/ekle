"""S4: kurulum betiği (`packaging/ekle_setup.iss`) ile uygulama kodunun tutarlılığı (durağan denetim).

Inno Setup derlenmez; yalnız metin karşılaştırılır:
- sihirbazın istemci tablosu (kimlik, dosya adı, klasör) `istemciler.ISTEMCILER` ile aynı,
- kısa bilgi metni `yasal_metinler.py` sabitlerinden AYNEN alınmış (hukuki metin ajanlarca değiştirilmez),
- kaldırmada silinen veri klasörleri `src.plat.yollar` Windows değerleriyle aynı.
"""

from __future__ import annotations

from pathlib import Path

from src import yasal_metinler
from src.mcp_server import istemciler

ISS = (Path(__file__).resolve().parent.parent / "packaging" / "ekle_setup.iss").read_text(encoding="utf-8-sig")


def _birlestir(metin: str) -> str:
    """Pascal'da `' + '` ile bölünmüş dizgileri ve satır sonlarını tek satıra indirir."""
    return " ".join(metin.replace("'' ", "' ").split())


def test_iss_istemci_kimlikleri_ve_dosyalari_kodla_ayni() -> None:
    for ist in istemciler.ISTEMCILER:
        assert f"'{ist.kimlik}'" in ISS, ist.kimlik
        assert f"'{ist.dosya_adi}'" in ISS, ist.dosya_adi
    # Klasör kuralları (Windows): ev tabanlı → USERPROFILE, uygulama verisi → userappdata.
    assert r"{%USERPROFILE}\.cursor" in ISS
    assert r"{%USERPROFILE}\.gemini" in ISS
    assert r"{%USERPROFILE}\.codex" in ISS
    assert r"{%USERPROFILE}\.gemini\config" in ISS
    assert r"{%USERPROFILE}\.gemini\antigravity" in ISS
    assert r"{userappdata}\Claude" in ISS
    assert r"{userappdata}\Code\User" in ISS
    assert r"LocalCache\Roaming" in ISS      # Microsoft Store (MSIX) Claude Desktop


def test_iss_kisa_bilgi_metni_yasal_sabitlerden_aynen() -> None:
    gorunen = ISS.replace("''", "'")
    parcalar = [yasal_metinler.MCP_BILGI_GIRIS, yasal_metinler.MCP_AVANTAJLAR[0],
                yasal_metinler.MCP_DEZAVANTAJLAR[0], yasal_metinler.MCP_BILGI_NOTU]
    # Pascal'da metin `' +\n '` ile bölünür: ardışık dizgileri birleştirip karşılaştır.
    duz = gorunen.replace("' +\n", "").replace("\r", "")
    duz = " ".join(duz.split()).replace("' '", "")
    for parca in parcalar:
        ilk = " ".join(parca.split())
        assert ilk in _normalle(duz), ilk[:60]


def _normalle(metin: str) -> str:
    """Pascal dizgi sınırlarını (`' + #13#10 + ... + '`) kaldırıp düz metin bırakır."""
    out = metin
    for ayirac in ("' + #13#10 + #13#10 +", "' +"):
        out = out.replace(ayirac, " ")
    out = out.replace("' ", " ").replace(" '", " ")
    return " ".join(out.split())


def test_iss_kaldirmada_veri_klasorleri_koddakiyle_ayni() -> None:
    from src.plat import yollar

    assert r"{localappdata}\EKLE\mcp_onay" in ISS
    assert r"{localappdata}\EKLE\ayarlar.json" in ISS
    # Kod tarafı (Windows): %LOCALAPPDATA%\EKLE\mcp_onay ve ...\ayarlar.json
    assert yollar.onay_dizini().name == "mcp_onay"
    assert yollar.onay_dizini().parent.name == "EKLE"
    assert yollar.ayar_dizini().name == "EKLE"
