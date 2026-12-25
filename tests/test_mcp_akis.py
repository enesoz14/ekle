"""SIRA4A M7 / SIRA4B B2 — MCP sunucusu TOPLU (uçtan uca) akış testi.

Tek `mcp` 2.x istemci bağlantısı üzerinden araç zincirinin TAMAMI sürülür:
araç listesi → dava_ac → dilekce_analiz → kararlari_tamamla → klasor_tara →
belge_listesi → onaysız sayfa_metni → veri_gonderme_onayi_iste → (kullanıcı onayı) →
onaylı sayfa_metni → ek_eslestir → acikta_kalanlar → ek_ata (kuru + uygulanan) →
belge_adi_ver (kuru + uygulanan) → disa_aktar (Tek PDF) → geçersiz mod hatası.

KUSUR-38 (SIRA4B B2): "değişiklik yok" kararı da bir MCP aracıdır
(`kararlari_tamamla`); masaüstündeki aynı `CaseSession.decide` yolunu
çağırır ve aşamayı DECIDED'a ilerletir. Temiz/tablosuz/numara hatalı dilekçe
senaryolarının üçü de uçtan uca yalnız MCP araçlarıyla geçer (yerel `oturum.decide` yok).

Yapay veri `tests/_session_yardim.py` ile üretilir; Ollama/Tesseract gerekmez
(`use_llm=False, ocr=False`). Onayı MCP aracı DEĞİL, sahte istemcinin masaüstü tarafı
verir (`src.mcp_server.onay.onay_ver`) — M3 kuralı: araç yalnız durum döner.
"""

from __future__ import annotations

import json
from pathlib import Path

from src.mcp_server import onay
from src.session import CaseSession
from tests._session_yardim import dava_kur

#: Sözleşmedeki araçlar (4.3a okuma, 4.4 yazma, 4.3c çeviri/dışa aktarma, 4.6 onay).
#: KUSUR-38 (SIRA4B B2): "değişiklik yok" kararı da bir araçtır.
BEKLENEN_ARACLAR = {
    "dava_ac",
    "dilekce_analiz",
    "klasor_tara",
    "tarama_durumu",
    "belge_listesi",
    "sayfa_metni",
    "ek_eslestir",
    "acikta_kalanlar",
    "hakem_dosyasi",
    "veri_gonderme_onayi_iste", "onay_penceresini_ac",
    "ek_ata",
    "ek_belge_degistir",
    "belge_adi_ver",
    "atif_cevapla",
    "numaralari_duzelt",
    "delil_tablosu_ekle",
    "delil_ek_dizisi",
    "onceki_son_ek_no_belirle",
    "kararlari_tamamla",
    "cevir",
    "ceviri_bekleyenler",
    "ceviri_ver",
    "ceviri_geri_al",
    "disa_aktar",
}


# --------------------------------------------------------------- test yardımcıları
def sunucu_kur(oturum: CaseSession):
    """Verilen oturumu kullanan MCP sunucusu (araçlar paylaşılan oturumla çalışır)."""
    from src.mcp_server.server import olustur_server

    return olustur_server(lambda: oturum)


def adimlari_calistir(server, adimlar: list[tuple]) -> list[dict]:
    """Adımları TEK istemci bağlantısında sırayla çalıştırır (gerçek `mcp` istemcisi).

    Adım biçimi: `("arac", <araç adı>, <argümanlar|argümanları üreten çağrılabilir>)` ya da
    `("yerel", <çağrılabilir>)` — ikincisi sahte istemcinin kendi tarafındaki iştir
    (kullanıcı kararı / onay). Dönen liste: ilk öğe araç listesi, sonrakiler adım sonuçları.
    """
    import anyio
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    alt_sunucu = server._lowlevel_server      # MCPServer'ın alt düzey sunucusu (yalnız test)
    sonuclar: list[dict] = []

    async def sunucu_tur(okuma, yazma):
        await alt_sunucu.run(okuma, yazma, alt_sunucu.create_initialization_options())

    async def tur() -> None:
        with anyio.fail_after(300):
            async with create_client_server_memory_streams() as (istemci_akis, sunucu_akis):
                async with ClientSession(*istemci_akis) as istemci:
                    async with anyio.create_task_group() as gorev:
                        gorev.start_soon(sunucu_tur, *sunucu_akis)
                        await istemci.initialize()
                        liste = await istemci.list_tools()
                        sonuclar.append({
                            "tur": "araclar",
                            "adlar": sorted(a.name for a in liste.tools),
                            "semalar": {a.name: (a.input_schema or {}) for a in liste.tools},
                        })
                        for adim in adimlar:
                            if adim[0] == "yerel":
                                sonuclar.append({"tur": "yerel", "deger": adim[1]()})
                                continue
                            _, ad, argumanlar = adim
                            if callable(argumanlar):
                                argumanlar = argumanlar()
                            yanit = await istemci.call_tool(ad, argumanlar or {})
                            metin = yanit.content[0].text if yanit.content else ""
                            sonuclar.append({"tur": "arac", "ad": ad,
                                             "hata": bool(yanit.is_error), "metin": metin})
                        gorev.cancel_scope.cancel()

    anyio.run(tur)
    return sonuclar


def veri(sonuc: dict) -> dict:
    """Araç çıktısını sözlük olarak döner; hata varsa testi açık Türkçe mesajla düşürür."""
    assert sonuc["tur"] == "arac", sonuc
    assert not sonuc["hata"], f"{sonuc['ad']} hata döndü: {sonuc['metin']}"
    return json.loads(sonuc["metin"])


def hata_metni(sonuc: dict) -> str:
    """Araç hata döndürmeli; Türkçe hata metnini döner."""
    assert sonuc["tur"] == "arac" and sonuc["hata"], sonuc
    return sonuc["metin"]


# ------------------------------------------------------------------------ testler
def test_arac_listesi_sozlesmedeki_tum_araclari_icerir() -> None:
    """`tools/list` tüm araçları ve JSON girdi şemalarını döner (eksik araç yok)."""
    oturum = CaseSession(use_llm=False, ocr=False)
    sonuc = adimlari_calistir(sunucu_kur(oturum), [])[0]
    assert set(sonuc["adlar"]) == BEKLENEN_ARACLAR, sonuc["adlar"]
    for ad, sema in sonuc["semalar"].items():
        assert isinstance(sema, dict) and sema, f"{ad} girdi şeması boş"


def test_uctan_uca_akis(tmp_path: Path, monkeypatch) -> None:
    """Tek istemci bağlantısında dava açma → dışa aktarma zinciri uçtan uca çalışır."""
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    cikti = tmp_path / "cikti"
    kimlikler: dict[str, str] = {}

    def belge_kimlikleri() -> str:
        """İndekslenmiş belgelerin kimlikleri (araç çıktısından sonra okunur)."""
        for belge in oturum.engine.documents:
            ad = belge.original_name.lower()
            if "kira" in ad:
                kimlikler["kira"] = belge.id
            elif "fatura" in ad:
                kimlikler["fatura"] = belge.id
        assert kimlikler.get("kira") and kimlikler.get("fatura"), "yapay belgeler bulunamadı"
        return kimlikler["fatura"]

    def onay_kullanici_verir() -> str:
        """Onayı KULLANICI tarafı (masaüstü yardımcısı) verir; MCP aracı onay vermez."""
        motor = oturum.engine
        onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder),
                      onay.metin_surumu(oturum), motor.output_dir)
        return str(motor.output_dir)

    adimlar = [
        ("arac", "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor),
                             "cikti": str(cikti)}),
        ("arac", "dilekce_analiz", None),
        ("arac", "kararlari_tamamla", {"onayla": True}),
        ("arac", "klasor_tara", None),
        ("arac", "belge_listesi", None),
        ("yerel", belge_kimlikleri),
        ("arac", "sayfa_metni",
         lambda: {"belge_id": kimlikler["kira"], "sayfalar": [1]}),
        ("arac", "veri_gonderme_onayi_iste", None),
        ("yerel", onay_kullanici_verir),
        ("arac", "sayfa_metni",
         lambda: {"belge_id": kimlikler["kira"], "sayfalar": [1]}),
        ("arac", "ek_eslestir", None),
        ("arac", "acikta_kalanlar", None),
        ("arac", "hakem_dosyasi", None),
        ("arac", "ek_ata",
         lambda: {"ek_no": 3, "belge_id": kimlikler["fatura"]}),
        ("arac", "ek_ata",
         lambda: {"ek_no": 3, "belge_id": kimlikler["fatura"], "onayla": True}),
        ("arac", "belge_adi_ver",
         lambda: {"belge_id": kimlikler["fatura"], "ad": "Fatura (2026)"}),
        ("arac", "belge_adi_ver",
         lambda: {"belge_id": kimlikler["fatura"], "ad": "Fatura (2026)", "onayla": True}),
        # belge_adi_ver metin sürümünü değiştirir → eski onay düşer (KUSUR-44); kullanıcı yeniden onaylar.
        ("yerel", onay_kullanici_verir),
        ("arac", "disa_aktar", {"mod": "Tek PDF"}),
        ("arac", "disa_aktar", {"mod": "Uydurma Mod"}),
    ]

    sonuclar = adimlari_calistir(server, adimlar)
    (_, acilis, analiz, karar, tarama, liste, _, metinsiz, onay_sorgu, _, metinli,
     eslesme, cekmece, _hakem, kuru_ata, ata, kuru_ad, ad, _, disa, gecersiz_mod) = sonuclar

    # 1) Araç listesi: sözleşmedeki araçların hepsi var.
    assert set(sonuclar[0]["adlar"]) == BEKLENEN_ARACLAR, sonuclar[0]["adlar"]

    # 2) dava_ac → analiz → karar → tarama
    assert veri(acilis)["asama"] == "opened"
    analiz_ozeti = veri(analiz)
    assert analiz_ozeti["ek_sayisi"] >= 3, analiz_ozeti
    assert analiz_ozeti["onay_gerekli"] is True, "onaysız akışta onay bayrağı yanlış"
    # KUSUR-38: "değişiklik yok" kararı MCP aracıyla verilir ve akış DECIDED'a ilerler.
    karar_ozeti = veri(karar)
    assert karar_ozeti["asama"] == "decided", karar_ozeti
    assert karar_ozeti["degisiklik_yok"] is True, karar_ozeti
    assert veri(tarama)["belge_sayisi"] == 4, veri(tarama)
    list_ozeti = veri(liste)
    assert list_ozeti["belge_sayisi"] == 4
    assert list_ozeti["belgeler"][0]["belge_no"] == 1
    assert list_ozeti["belgeler"][0]["sayfa_araligi"] == "1-1"

    # 3) Onaysız: metin YOK, yalnız üst bilgi + onay bayrağı.
    metinsiz_ozet = veri(metinsiz)
    assert metinsiz_ozet["onay_gerekli"] is True
    assert [s["metin"] for s in metinsiz_ozet["sayfalar"]] == [""]
    assert metinsiz_ozet["gonderilen_karakter"] == 0
    onay_bilgi = veri(onay_sorgu)
    assert onay_bilgi["onayli"] is False and onay_bilgi["onay_gerekli"] is True
    assert onay_bilgi["sorumluluk_metni"], "sorumluluk reddi taslağı boş"

    # 4) Kullanıcı onayından sonra metin gelir; sayfa sınırına uyulur.
    onayli_ozet = veri(metinli)
    assert onayli_ozet["onayli"] is True and onayli_ozet["onay_gerekli"] is False
    sayfa = onayli_ozet["sayfalar"][0]
    assert "KIRA" in sayfa["metin"].upper(), sayfa
    assert 0 < sayfa["karakter"] <= onayli_ozet["karakter_siniri"]
    assert sayfa["page_index"] == 0

    # 5) Eşleştirme + çekmece (fatura açıkta kalır).
    eslesme_ozeti = veri(eslesme)
    assert eslesme_ozeti["eslesme_sayisi"] >= 3, eslesme_ozeti
    assert eslesme_ozeti["acikta_kalan_sayisi"] >= 1, eslesme_ozeti
    cekmece_ozeti = veri(cekmece)
    assert cekmece_ozeti["acikta_kalan_sayisi"] == eslesme_ozeti["acikta_kalan_sayisi"]
    assert cekmece_ozeti["belgeler"], "çekmecede beklenen belge yok"

    # 6) Kuru çalışma durumu değiştirmez; onaylı çağrı uygular ve geri alınabilir adım yazar.
    kuru_ozet = veri(kuru_ata)
    assert kuru_ozet["uygulandi"] is False and kuru_ozet["dry_run"] is True
    assert kuru_ozet["onay_bekliyor"] is True and kuru_ozet["onay_notu"]
    ata_ozeti = veri(ata)
    assert ata_ozeti["uygulandi"] is True and ata_ozeti["eslesme_id"], ata_ozeti
    assert oturum.engine._undo_stack, "onaylı yazma geri alma adımı yazmadı"
    uygulanan = oturum.engine.match_by_id(ata_ozeti["eslesme_id"])
    assert uygulanan is not None and uygulanan.annex_number == 3

    # 7) Belge adı: kuru çalışma değiştirmez, onaylı çağrı adı yazar.
    kuru_ad_ozeti = veri(kuru_ad)
    assert kuru_ad_ozeti["dry_run"] is True and kuru_ad_ozeti["yeni_ad"] == "Fatura (2026)"
    ad_ozeti = veri(ad)
    assert ad_ozeti["uygulandi"] is True and ad_ozeti["yeni_ad"] == "Fatura (2026)"
    assert any(b.original_name == "Fatura (2026)" for b in oturum.engine.documents)

    # 8) Dışa aktarma gerçek dosya üretir; geçersiz mod Türkçe hata verir (oturum bozulmaz).
    disa_ozeti = veri(disa)
    assert disa_ozeti["mod"] == "Tek PDF", disa_ozeti
    assert disa_ozeti["birlesik_pdf"], disa_ozeti
    assert Path(disa_ozeti["birlesik_pdf"]).is_file(), disa_ozeti["birlesik_pdf"]
    mod_hatasi = hata_metni(gecersiz_mod)
    assert "Tek PDF" in mod_hatasi and "Ayrı" in mod_hatasi, mod_hatasi
    assert oturum.stage.value == disa_ozeti["asama"]

