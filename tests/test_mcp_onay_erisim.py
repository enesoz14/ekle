"""SIRA5B B5 — onay erişim koruması (KUSUR-41: onayı yalnız masaüstü verir).

Yalnız testtir; uygulama kodu değişmez. Dört koruma sınanır:
(a) MCP modül kaynaklarında (onay.py dışında) onay verme/silme/imza/sır çağrısı yok,
(b) MCP araçları istemci ayar dosyasına ve uygulama ayarlarına yazamaz,
(c) araç adlarında onay/kayıt/istemci/ayar geçmez,
(d) onay aracını çağırmak onay DURUMUNU değiştirmez.
Yapay veri; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.mcp_server import onay
from src.session import CaseSession
from tests._session_yardim import dava_kur
from tests.test_mcp_okuma import arac_json, sunucu_kur

#: MCP paketi kaynak klasörü.
MCP_KOK = Path(__file__).resolve().parents[1] / "src" / "mcp_server"

#: onay.py DIŞINDA geçmemesi gereken onay verme/silme/imza/sır izleri.
ONAY_IZLERI = re.compile(r"onay_ver\(|onay_kaldir\(|_imza\(|mcp_sir")

#: Araç adlarında geçmemesi gereken alt dizgiler (onay/kayıt/istemci/ayar).
YASAK_AD_PARCA = ("onay_ver", "onayla_", "kayit", "istemci", "ayar")


def _mcp_kaynaklari() -> dict[str, str]:
    """MCP paketindeki tüm modüllerin kaynağı (dosya adı → metin)."""
    return {yol.name: yol.read_text(encoding="utf-8")
            for yol in sorted(MCP_KOK.glob("*.py"))}


def hazir_sunucu(tmp_path: Path):
    """Yapay dilekçe/klasörle açılmış dava taşıyan sunucu + oturum."""
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    sunucu = sunucu_kur(oturum)
    arac_json(sunucu, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    return sunucu, oturum


def test_kaynaklarda_onay_verme_cagrisi_yok() -> None:
    """(a) onay.py dışındaki MCP modülleri onay veremez/silemez (yorumlar dahil)."""
    ihlaller = [(ad, ONAY_IZLERI.search(metin).group(0))
                for ad, metin in _mcp_kaynaklari().items()
                if ad != "onay.py" and ONAY_IZLERI.search(metin)]
    assert ihlaller == [], f"onay.py dışında onay çağrısı bulundu: {ihlaller}"


def test_araclar_istemci_ve_ayar_yazmaz() -> None:
    """(b) araçlar ve sunucu istemci kaydına / uygulama ayarlarına yazamaz."""
    kaynaklar = _mcp_kaynaklari()
    for ad in ("araclar.py", "server.py"):
        metin = kaynaklar[ad]
        assert "istemciler" not in metin, f"{ad} istemci kayıt modülünü kullanıyor"
        assert "ayarlar.yaz" not in metin, f"{ad} uygulama ayarlarına yazıyor"


def test_arac_adlarinda_onay_ve_ayar_yok(tmp_path: Path) -> None:
    """(c) sunucudaki araç adları onay/kayıt/istemci/ayar işlevi vaat etmez."""
    sunucu, _ = hazir_sunucu(tmp_path)
    adlar = [t.name for t in sunucu._tool_manager.list_tools()]
    kotu = [ad for ad in adlar if any(parca in ad.lower() for parca in YASAK_AD_PARCA)]
    assert kotu == [], f"yasak alt dizge taşıyan araç adları: {kotu}"


def test_onay_araci_onay_vermez(tmp_path: Path, monkeypatch) -> None:
    """(d) veri_gonderme_onayi_iste çağrısı onay durumunu DEĞİŞTİRMEZ."""
    onay_klasoru = tmp_path / "onay"
    onay_klasoru.mkdir()
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(onay_klasoru))
    monkeypatch.delenv("EKLE_MCP_ONAY", raising=False)

    sunucu, oturum = hazir_sunucu(tmp_path)
    motor = oturum.engine
    kimlik = onay.dava_kimligi(motor.petition, motor.client_folder)
    surum = onay.metin_surumu(oturum)
    assert onay.durum(kimlik, surum)["onayli"] is False

    cikti = arac_json(sunucu, "veri_gonderme_onayi_iste")
    assert cikti["onayli"] is False
    assert onay.durum(kimlik, surum)["onayli"] is False
    assert not list(onay_klasoru.glob("*.json")), "onay kaydı dosyası oluşmamalı"
