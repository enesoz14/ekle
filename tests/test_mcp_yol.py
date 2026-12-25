"""SIRA4B B3 — KUSUR-40: `dava_ac` yol kısıtı testleri.

Dış istemcinin verdiği dilekçe/klasör/çıktı yolları denetlenir:
* yol MUTLAK olmalı (göreli yol reddedilir),
* dilekçe ve klasör MEVCUT olmalı (çıktı klasörü henüz yoksa oluşturulabilir),
* sistem klasörleri (``C:\\Windows``, ``Program Files``) ve sürücü kökü reddedilir,
* ``EKLE_MCP_IZINLI_KOKLER`` (``;`` ayraçlı) tanımlıysa yollar bu köklerin altında olmalı.

Gerçek `mcp` 2.x istemcisi bellek içi taşımayla sürülür; yapay dava
`tests/_session_yardim.py` ile kurulur (Ollama/Tesseract gerekmez).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from src import plat
from src.mcp_server import onay
from src.mcp_server.araclar import IZINLI_KOKLER_DEGISKENI
from src.session import CaseSession
from tests._session_yardim import dava_kur


# --------------------------------------------------------------- test yardımcıları
def sunucu_kur(oturum: CaseSession):
    """Verilen oturumu kullanan MCP sunucusu (araçlar paylaşılan oturumla çalışır)."""
    from src.mcp_server.server import olustur_server

    return olustur_server(lambda: oturum)


def arac_cagir(server, ad: str, argumanlar: dict | None = None) -> tuple[bool, str]:
    """Aracı gerçek MCP istemcisiyle bellek içinde çağırır; (hata_mı, metin) döner."""
    import anyio
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    alt_sunucu = server._lowlevel_server      # MCPServer'ın alt düzey sunucusu (yalnız test)

    async def sunucu_tur(okuma, yazma):
        await alt_sunucu.run(okuma, yazma, alt_sunucu.create_initialization_options())

    async def tur():
        with anyio.fail_after(120):
            async with create_client_server_memory_streams() as (istemci_akis, sunucu_akis):
                async with ClientSession(*istemci_akis) as istemci:
                    async with anyio.create_task_group() as gorev:
                        gorev.start_soon(sunucu_tur, *sunucu_akis)
                        await istemci.initialize()
                        sonuc = await istemci.call_tool(ad, argumanlar or {})
                        gorev.cancel_scope.cancel()
                        metin = sonuc.content[0].text if sonuc.content else ""
                        return bool(sonuc.is_error), metin

    return anyio.run(tur)


def arac_hatasi(server, ad: str, argumanlar: dict | None = None) -> str:
    """Araç hata döndürmeli; Türkçe hata metnini döner."""
    hata, metin = arac_cagir(server, ad, argumanlar)
    assert hata, f"{ad} hata bekleniyordu, çıktı: {metin}"
    return metin


def arac_json(server, ad: str, argumanlar: dict | None = None) -> dict:
    """Araç çıktısının JSON sözlüğü; hata varsa testi açık Türkçe mesajla düşürür."""
    hata, metin = arac_cagir(server, ad, argumanlar)
    assert not hata, f"{ad} hata döndü: {metin}"
    return json.loads(metin)


def _sistem_kok() -> Path:
    """Sistem klasörü (Windows'ta ``C:\\Windows``); testler için makineye göre belirlenir."""
    if plat.mac_mu():
        return Path("/System")
    return Path(os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "C:/Windows")


# ------------------------------------------------------------------------ testler
def test_goreli_yol_reddedilir(tmp_path: Path, monkeypatch) -> None:
    """Göreli dilekçe yolu anlaşılır Türkçe hatayla reddedilir (mutlak yol istenir)."""
    monkeypatch.delenv(IZINLI_KOKLER_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))

    mesaj = arac_hatasi(server, "dava_ac", {
        "dilekce": Path(dilekce).name, "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    assert "mutlak" in mesaj.lower(), mesaj
    assert "tam yol" in mesaj.lower(), mesaj


def test_sistem_klasoru_reddedilir(tmp_path: Path, monkeypatch) -> None:
    """Sistem klasörü (``C:\\Windows``) dilekçe/klasör olarak verilemez."""
    monkeypatch.delenv(IZINLI_KOKLER_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    sistem = _sistem_kok()

    mesaj = arac_hatasi(server, "dava_ac", {
        "dilekce": str(sistem / "dilekce.docx"), "klasor": str(klasor),
        "cikti": str(tmp_path / "cikti")})
    assert "sistem" in mesaj.lower(), mesaj

    mesaj = arac_hatasi(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(sistem),
        "cikti": str(tmp_path / "cikti")})
    assert "sistem" in mesaj.lower(), mesaj


def test_surucu_koku_cikti_olarak_reddedilir(tmp_path: Path, monkeypatch) -> None:
    """Sürücü kökü (ör. ``C:\\``) çıktı klasörü olamaz; dava açılmaz."""
    monkeypatch.delenv(IZINLI_KOKLER_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    kok = Path(tmp_path).anchor                       # 'C:\\' (POSIX'te '/')

    mesaj = arac_hatasi(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": kok})
    assert "kök" in mesaj.lower(), mesaj


def test_izinli_kok_disi_reddedilir(tmp_path: Path, monkeypatch) -> None:
    """`EKLE_MCP_IZINLI_KOKLER` tanımlıysa dışındaki yollar reddedilir, altındaki geçer."""
    izinli = tmp_path / "izinli"
    izinli.mkdir()
    disarida_dilekce, disarida_klasor = dava_kur(tmp_path / "disarida")
    icerde_dilekce, icerde_klasor = dava_kur(izinli)

    monkeypatch.setenv(IZINLI_KOKLER_DEGISKENI, str(izinli))
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))

    mesaj = arac_hatasi(server, "dava_ac", {
        "dilekce": str(disarida_dilekce), "klasor": str(disarida_klasor),
        "cikti": str(izinli / "cikti")})
    assert "izinli" in mesaj.lower(), mesaj

    # İzinli kökün altındaki dava açılır (kısıt çalışıyor ama bağlayıcı değil).
    acilis = arac_json(server, "dava_ac", {
        "dilekce": str(icerde_dilekce), "klasor": str(icerde_klasor),
        "cikti": str(izinli / "cikti")})
    assert acilis["asama"] == "opened", acilis


def test_yol_kisiti_onay_durumunu_etkilemez(tmp_path: Path, monkeypatch) -> None:
    """Geçerli yollarda kısıt sessizce geçer; dava açılır ve onay kapısı kapalı kalır."""
    monkeypatch.delenv(IZINLI_KOKLER_DEGISKENI, raising=False)
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)

    acilis = arac_json(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    assert acilis["asama"] == "opened"
    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is False


def test_karisik_ayracli_unc_ve_uzun_yol_oneki_reddedilir():
    """KUSUR-53b: karışık ayraçlı yollar Path ile UNC'ye dönüşüp denetimi aşmamalı."""
    import pytest
    from src.mcp_server.araclar import AracHatasi, _yol_denetle

    for yol in ("/\\?\\C:\\Windows", "/\\?\\C:\\Windows\\System32", "\\/?/C:/Windows",
                "\\/localhost/C$/Windows", "\\\\?\\C:\\Windows", "//srv/paylasim"):
        for cikti in (False, True):
            with pytest.raises(AracHatasi):
                _yol_denetle(yol, "Klasör", cikti=cikti)


def test_bosluklu_bilesen_sistem_denetimini_asmaz():
    """KUSUR-53c: yalnız boşluktan oluşan ara bileşen sistem kökü denetimini aşmamalı."""
    import pytest
    from src.mcp_server.araclar import AracHatasi, _yol_denetle

    for yol in ("C:\\Windows\\ \\x", "C:\\ProgramData\\ \\x", "C:\\Program Files\\ \\x"):
        with pytest.raises(AracHatasi):
            _yol_denetle(yol, "Çıktı klasörü", cikti=True)
