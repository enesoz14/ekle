"""SIRA4A M2 — MCP okuma araçları (4.3a) testleri.

Gerçek `mcp` 2.x istemcisi bellek içi taşımayla "sahte istemci" olarak sürülür
(`ClientSession` + `create_client_server_memory_streams`); araçlar HTTP'siz çağrılır.
Yapay dava `tests/_session_yardim.py` ile kurulur; Ollama/Tesseract gerekmez
(`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import onay
from src.session import CaseSession
from tests._session_yardim import dava_kur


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


def arac_json(server, ad: str, argumanlar: dict | None = None) -> dict:
    """Araç çağrısının JSON çıktısı; hata varsa testi açık Türkçe mesajla düşürür."""
    hata, metin = arac_cagir(server, ad, argumanlar)
    assert not hata, f"{ad} hata döndü: {metin}"
    return json.loads(metin)


def arac_hatasi(server, ad: str, argumanlar: dict | None = None) -> str:
    """Araç hata döndürmeli; Türkçe hata metnini döner."""
    hata, metin = arac_cagir(server, ad, argumanlar)
    assert hata, f"{ad} hata bekleniyordu, çıktı: {metin}"
    return metin


def sunucu_kur(oturum: CaseSession):
    """Verilen oturumu kullanan MCP sunucusu (araçlar paylaşılan oturumla çalışır)."""
    from src.mcp_server.server import olustur_server

    return olustur_server(lambda: oturum)


def test_okuma_araclari_akisi(tmp_path: Path) -> None:
    """dava_ac → dilekce_analiz → klasor_tara → belge_listesi → sayfa_metni → eşleştirme."""
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)

    acilis = arac_json(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    assert acilis["asama"] == "opened"

    analiz = arac_json(server, "dilekce_analiz")
    assert analiz["ek_sayisi"] >= 3, analiz
    assert analiz["dilekce"] == "dilekce.docx"
    assert any(e["ek_no"] == 1 for e in analiz["ekler"])

    # Kararlar verilmeden tarama yapılamaz (anlaşılır Türkçe hata).
    mesaj = arac_hatasi(server, "klasor_tara")
    assert "dilekçe analizi" in mesaj.lower()

    oturum.decide(apply_fix=False, add_table=False)

    tarama = arac_json(server, "klasor_tara")
    assert tarama["belge_sayisi"] == 4, tarama

    liste = arac_json(server, "belge_listesi")
    assert liste["belge_sayisi"] == 4
    ilk = liste["belgeler"][0]
    assert ilk["belge_no"] == 1
    assert ilk["sayfa_araligi"] == "1-1"
    assert ilk["ad"] and ilk["tur"]
    assert isinstance(ilk["alt_belgeler"], list)

    # KUSUR-46: onaysız modda dosya adı gizli (belge_001.pdf); gerçek ad motordan bulunur.
    assert all(b["ad"].startswith("belge_") for b in liste["belgeler"]), liste["belgeler"]
    kira_id = next(b.id for b in oturum.engine.documents if "kira" in b.original_name.lower())
    kira = next(b for b in liste["belgeler"] if b["belge_id"] == kira_id)
    # M3 onay kapısı: müvekkil metni yalnız kullanıcı onayıyla döner. Testte onayı
    # masaüstü uygulamasının kullandığı yardımcı verir (MCP aracı onay VERMEZ).
    motor = oturum.engine
    onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder),
                  onay.metin_surumu(oturum), motor.output_dir)
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": kira["belge_id"], "sayfalar": [1]})
    assert sayfa["sayfalar"][0]["sayfa"] == 1
    assert "KIRA" in sayfa["sayfalar"][0]["metin"].upper()
    assert sayfa["sayfalar"][0]["page_index"] == 0

    eslesme = arac_json(server, "ek_eslestir")
    assert eslesme["eslesme_sayisi"] >= 1, eslesme
    assert eslesme["eslesmeler"][0]["belge_adi"]
    assert eslesme["eslesmeler"][0]["belge_no"] >= 1

    cekmece = arac_json(server, "acikta_kalanlar")
    assert cekmece["acikta_kalan_sayisi"] == eslesme["acikta_kalan_sayisi"]


def test_oturum_yoksa_turkce_hata() -> None:
    """dava_ac çağrılmadan okuma araçları 'Önce dava_ac çağırın.' der."""
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    for arac in ("dilekce_analiz", "klasor_tara", "belge_listesi", "acikta_kalanlar"):
        mesaj = arac_hatasi(server, arac)
        assert "dava_ac" in mesaj, mesaj


def test_sayfa_metni_girdi_kontrolleri(tmp_path: Path) -> None:
    """Sayfa sayısı sınırı, aralık ve kimlik hataları anlaşılır Türkçe olur."""
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    arac_json(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(tmp_path / "cikti")})
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    belge_id = oturum.engine.documents[0].id

    mesaj = arac_hatasi(server, "sayfa_metni", {"belge_id": belge_id, "sayfalar": []})
    assert "sayfa" in mesaj.lower()

    mesaj = arac_hatasi(server, "sayfa_metni",
                        {"belge_id": belge_id, "sayfalar": list(range(1, 12))})
    assert "10" in mesaj

    mesaj = arac_hatasi(server, "sayfa_metni", {"belge_id": belge_id, "sayfalar": [9]})
    assert "aralık" in mesaj.lower()

    mesaj = arac_hatasi(server, "sayfa_metni", {"belge_id": "yok", "sayfalar": [1]})
    assert "Belge bulunamadı" in mesaj


def test_dilekce_analiz_ek_onerisi_sorusu_ve_secimi(tmp_path: Path) -> None:
    """4.5: dilekce_analiz çıktısı ek önerisi sorusunu ve seçimi taşır; tarama yapılmaz."""
    dilekce, klasor = dava_kur(tmp_path)
    sunucu = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    arac_json(sunucu, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor)})

    sorulmadi = arac_json(sunucu, "dilekce_analiz")["ek_onerisi"]
    assert sorulmadi["secim"] == "sorulmadi" and "Ek tespiti" in sorulmadi["soru"]
    assert arac_json(sunucu, "dilekce_analiz", {"ek_onerisi": False})["ek_onerisi"]["secim"] == "kapali"
    acik = arac_json(sunucu, "dilekce_analiz", {"ek_onerisi": True})["ek_onerisi"]
    assert acik["secim"] == "acik" and "Başlık 6" in acik["durum"]