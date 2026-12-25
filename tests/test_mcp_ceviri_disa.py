"""SIRA4A M5 — MCP çeviri (`cevir`) ve dışa aktarma (`disa_aktar`) araç testleri (4.3c).

Gerçek `mcp` 2.x istemcisi bellek içi taşımayla "sahte istemci" olarak sürülür. Yapay dava
`tests/_session_yardim.py` ile kurulur; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
Kurallar: Ollama yoksa `cevir` açık Türkçe hata verir (sunucu çökmez), istemciye çeviri METNİ
gitmez, `disa_aktar` modları Tek PDF/Ayrı/İkisi/UYAP ve UYAP sınırları (5 belge, 10 MB, %95).
"""

from __future__ import annotations

import json
from pathlib import Path

from src.models.schemas import SessionStage, TranslationResult
from src.session import CaseSession
from tests._session_yardim import dava_kur

#: Geçerli mod listesi (hata mesajında istemciye döner).
MOD_LISTESI = "'Tek PDF', 'Ayrı', 'İkisi', 'UYAP'"


# --------------------------------------------------------------- test yardımcıları
def arac_cagir(server, ad: str, argumanlar: dict | None = None) -> tuple[bool, str]:
    """Aracı gerçek MCP istemcisiyle bellek içinde çağırır; (hata_mı, metin) döner."""
    import anyio
    from mcp import ClientSession as McpIstemci
    from mcp.shared.memory import create_client_server_memory_streams

    alt_sunucu = server._lowlevel_server      # MCPServer'ın alt düzey sunucusu (yalnız test)

    async def sunucu_tur(okuma, yazma):
        await alt_sunucu.run(okuma, yazma, alt_sunucu.create_initialization_options())

    async def tur():
        with anyio.fail_after(180):
            async with create_client_server_memory_streams() as (istemci_akis, sunucu_akis):
                async with McpIstemci(*istemci_akis) as istemci:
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


def sunucu_kur(oturum: CaseSession):
    """Verilen oturumu kullanan MCP sunucusu (araçlar paylaşılan oturumla çalışır)."""
    from src.mcp_server.server import olustur_server

    return olustur_server(lambda: oturum)


def dava_ac(server, dilekce: Path, klasor: Path, cikti: Path) -> dict:
    """MCP `dava_ac` aracıyla oturumu bağlar (paylaşılan oturum ancak böyle tanınır)."""
    return arac_json(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(cikti)})


def acilmis_oturum(tmp_path: Path) -> tuple[CaseSession, object]:
    """Yapay dava açıldı (aşama OPENED); eşleştirme YOK."""
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, dilekce, klasor, tmp_path / "cikti")
    assert oturum.stage is SessionStage.OPENED
    return oturum, server


def eslesmis_oturum(tmp_path: Path) -> tuple[CaseSession, object]:
    """Yapay dava: analiz + karar + indeks + eşleştirme tamam (aşama MATCHED)."""
    oturum, server = acilmis_oturum(tmp_path)
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    oturum.match()
    assert oturum.stage is SessionStage.MATCHED
    return oturum, server


def _onayla(oturum: CaseSession) -> None:
    """Kullanıcı onayı (masaüstü yardımcısı); onaysız modda dosya adı/yol gizlidir (KUSUR-51)."""
    from src.mcp_server import onay

    motor = oturum.engine
    onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder),
                  onay.metin_surumu(oturum), motor.output_dir)


def ekteki_eslesmeler(oturum: CaseSession, ek_no: int) -> list:
    """Ekin reddedilmemiş eşleşmeleri, ek içi sıraya göre (belge_no 1 tabanlı)."""
    return sorted(
        (m for m in oturum.engine.matching.matches
         if m.annex_number == ek_no and m.status.value != "user_rejected"),
        key=lambda m: m.order_in_annex,
    )


def ceviri_ekle(oturum: CaseSession, m, metin: str = "GIZLI CEVIRI METNI") -> TranslationResult:
    """Eşleşme için sahte `TranslationResult` üretip oturuma yazar (Ollama çağrısı YOK)."""
    tr = TranslationResult(
        document_id=m.document_id, segment_id=m.segment_id, source_language="en",
        target_language="tr", translated_text=metin, model="sahte-model")
    oturum.engine.translations[m.id] = tr
    return tr


# ------------------------------------------------------------------ ön koşullar
def test_oturum_yoksa_cevir_ve_disa_aktar_uyarir() -> None:
    """Dava açılmadan iki araç da 'Önce dava_ac çağırın.' der (Türkçe)."""
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    for ad, argumanlar in (("cevir", {}), ("disa_aktar", {"mod": "Tek PDF"})):
        hata, metin = arac_cagir(server, ad, argumanlar)
        assert hata, f"{ad} oturumsuz çağrıda hata vermedi: {metin}"
        assert "Önce dava_ac çağırın." in metin, f"{ad}: {metin}"


def test_eslesme_oncesi_araclar_uyarir(tmp_path: Path) -> None:
    """Eşleştirme yokken iki araç da anlaşılır Türkçe ön koşul hatası verir."""
    _, server = acilmis_oturum(tmp_path)
    for ad, argumanlar in (("cevir", {}), ("disa_aktar", {"mod": "UYAP"})):
        hata, metin = arac_cagir(server, ad, argumanlar)
        assert hata, f"{ad} eşleştirme yokken hata vermedi: {metin}"
        assert "ek_eslestir" in metin, f"{ad}: {metin}"


# --------------------------------------------------------------------- mod doğrulama
def test_gecersiz_mod_turkce_hata_verir(tmp_path: Path) -> None:
    """Geçersiz mod adı: ne yapılacağını söyleyen Türkçe hata (geçerli modlar listelenir)."""
    oturum, server = eslesmis_oturum(tmp_path)
    for bozuk in ("Kargo", "", "   "):
        hata, metin = arac_cagir(server, "disa_aktar", {"mod": bozuk})
        assert hata, f"mod={bozuk!r} hata vermedi: {metin}"
        assert MOD_LISTESI in metin, f"mod={bozuk!r}: {metin}"
    assert oturum.stage is SessionStage.MATCHED, "geçersiz mod aşamayı değiştirmemeli"


def test_arac_girdi_semalari_istemciye_acik() -> None:
    """`tools/list` çıktısında iki aracın girdi şeması JSON dostu ve mod zorunlu."""
    import asyncio

    from src.mcp_server.server import olustur_server

    server = olustur_server(lambda: CaseSession(use_llm=False, ocr=False))
    araclar = {a.name: a for a in asyncio.run(server.list_tools())}
    assert "cevir" in araclar and "disa_aktar" in araclar, sorted(araclar)
    assert araclar["cevir"].description
    sema = araclar["disa_aktar"].input_schema
    assert sema.get("type") == "object", sema
    assert "mod" in sema.get("properties", {}), sema
    assert "mod" in (sema.get("required") or []), sema
    json.dumps(sema)


# ---------------------------------------------------------------- dışa aktarma (4.3c)
def test_tek_pdf_cikti_uretir(tmp_path: Path) -> None:
    """'Tek PDF' modu birleşik PDF üretir; çıktı dosyası gerçekten vardır."""
    oturum, server = eslesmis_oturum(tmp_path)
    _onayla(oturum)
    yanit = arac_json(server, "disa_aktar", {"mod": "Tek PDF"})
    assert yanit["islem"] == "disa_aktar"
    assert yanit["mod"] == "Tek PDF" and yanit["mod_kodu"] == "single_merged"
    assert yanit["asama"] == SessionStage.EXPORTED.value
    assert yanit["birlesik_pdf"], yanit
    assert Path(yanit["birlesik_pdf"]).is_file(), yanit["birlesik_pdf"]
    assert yanit["toplam_sayfa"] > 0
    assert yanit["mesaj"]


def test_ayri_ve_ikisi_modlari_cikti_uretir(tmp_path: Path) -> None:
    """'Ayrı' ayrı PDF klasörü, 'İkisi' hem birleşik hem ayrı dosyalar üretir."""
    oturum, server = eslesmis_oturum(tmp_path)
    _onayla(oturum)
    ayri = arac_json(server, "disa_aktar", {"mod": "Ayrı"})
    assert ayri["mod_kodu"] == "separate_folder"
    assert ayri["ayri_dosyalar"], ayri
    for yol in ayri["ayri_dosyalar"]:
        assert Path(yol).is_file(), yol

    ikisi = arac_json(server, "disa_aktar", {"mod": "İkisi"})   # Türkçe büyük harf
    assert ikisi["mod_kodu"] == "both"
    assert ikisi["birlesik_pdf"] and Path(ikisi["birlesik_pdf"]).is_file()
    assert ikisi["ayri_dosyalar"], ikisi


def test_uyap_modu_sinirlari_uygular(tmp_path: Path) -> None:
    """UYAP modu: en fazla 5 dosya, her biri 10 MB altı; sınırlar çıktıda bildirilir."""
    oturum, server = eslesmis_oturum(tmp_path)
    _onayla(oturum)
    yanit = arac_json(server, "disa_aktar", {"mod": "uyap"})    # küçük harf de geçerli
    assert yanit["mod_kodu"] == "uyap_packed"
    sinirlar = yanit["uyap_sinirlari"]
    assert sinirlar["en_fazla_belge"] == 5, sinirlar
    assert sinirlar["belge_basi_mb"] == 10.0, sinirlar
    assert sinirlar["guvenlik_payi"] == 0.95, sinirlar
    assert yanit["uyap_dosyalari"], yanit
    assert len(yanit["uyap_dosyalari"]) <= sinirlar["en_fazla_belge"], yanit["uyap_dosyalari"]
    for dosya in yanit["uyap_dosyalari"]:
        assert Path(dosya["dosya"]).is_file(), dosya
        assert dosya["boyut_mb"] < sinirlar["belge_basi_mb"], dosya
        assert dosya["sira"] >= 1 and dosya["icerik"]


# --------------------------------------------------------------------- çeviri (4.3c)
def test_cevir_llm_kapali_acik_hata(tmp_path: Path) -> None:
    """Yapay zekâ kapalıyken `cevir` çökmez; ne yapılacağını söyleyen Türkçe hata verir."""
    oturum, server = eslesmis_oturum(tmp_path)
    assert oturum.engine.use_llm is False
    hata, metin = arac_cagir(server, "cevir", {})
    assert hata, metin
    assert "Ollama" in metin and "KAPALI" in metin, metin
    assert oturum.engine.translations == {}, "çeviri kapalıyken çeviri yazılmamalı"


def test_cevir_ollama_yok_acik_hata(tmp_path: Path, monkeypatch) -> None:
    """Ollama erişilemezse açık hata: sunucu ayakta kalır, durum değişmez."""
    from src.ai_local import ollama_client

    oturum, server = eslesmis_oturum(tmp_path)
    monkeypatch.setattr(oturum.engine, "use_llm", True)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)
    hata, metin = arac_cagir(server, "cevir", {})
    assert hata, metin
    assert "Ollama çalışmıyor ya da kurulu değil" in metin, metin
    assert oturum.engine.translations == {}


def test_cevir_ek_no_yoksa_hata(tmp_path: Path) -> None:
    """Dilekçede olmayan ek numarası: anlaşılır Türkçe hata."""
    _, server = eslesmis_oturum(tmp_path)
    hata, metin = arac_cagir(server, "cevir", {"ek_no": 99})
    assert hata, metin
    assert "EK-99" in metin and "dilekce_analiz" in metin, metin
    hata, metin = arac_cagir(server, "cevir", {"ek_no": 0})
    assert hata, metin
    assert "Ek numarası" in metin, metin


def test_cevir_calistirir_ve_metin_dondurmez(tmp_path: Path, monkeypatch) -> None:
    """Çeviri oturum üzerinden çalıştırılır; çıktıda çeviri METNİ yer almaz."""
    from src.ai_local import ollama_client

    oturum, server = eslesmis_oturum(tmp_path)
    monkeypatch.setattr(oturum.engine, "use_llm", True)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    m = ekteki_eslesmeler(oturum, 1)[0]
    cagrilar: list[str] = []

    def sahte_translate(progress=None, cancel=None, translate_progress=None):
        cagrilar.append("translate")
        ceviri_ekle(oturum, m)

    monkeypatch.setattr(oturum, "translate", sahte_translate)

    hata, metin = arac_cagir(server, "cevir", {})
    assert not hata, metin
    assert cagrilar == ["translate"], "çeviri CaseSession.translate ile çalıştırılmalı"
    yanit = json.loads(metin)
    assert yanit["islem"] == "cevir"
    assert yanit["yeni_ceviri_sayisi"] == 1, yanit
    assert yanit["cevrilen_belge_sayisi"] == 1, yanit
    satir = yanit["ceviriler"][0]
    assert satir["ek_no"] == 1 and satir["kaynak_dil"] == "en"
    assert satir["model"] == "sahte-model"
    assert satir["metin_uzunlugu"] == len("GIZLI CEVIRI METNI")
    assert satir["zaman_asimi"] is False
    assert "GIZLI CEVIRI METNI" not in metin, "çeviri metni istemciye gitmemeli"


def test_cevir_ek_no_kapsami_daraltir(tmp_path: Path, monkeypatch) -> None:
    """`ek_no` verilirse yalnız o ekin belgeleri raporlanır; ikinci çağrı yeni iş üretmez."""
    from src.ai_local import ollama_client

    oturum, server = eslesmis_oturum(tmp_path)
    monkeypatch.setattr(oturum.engine, "use_llm", True)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    m1 = ekteki_eslesmeler(oturum, 1)[0]

    def sahte_translate(progress=None, cancel=None, translate_progress=None):
        ceviri_ekle(oturum, m1)

    monkeypatch.setattr(oturum, "translate", sahte_translate)

    ek1 = arac_json(server, "cevir", {"ek_no": 1})
    assert ek1["ek_no"] == 1
    assert ek1["kapsam_belge_sayisi"] == 1, ek1
    assert ek1["yeni_ceviri_sayisi"] == 1, ek1

    ek2 = arac_json(server, "cevir", {"ek_no": 2})
    assert ek2["ek_no"] == 2
    assert ek2["cevrilen_belge_sayisi"] == 0, ek2
    assert "Çevrilecek belge bulunamadı" in ek2["mesaj"], ek2

