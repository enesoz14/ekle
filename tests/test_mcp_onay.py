"""SIRA4A M3 — onay kapısı, veri azaltma ve işlem günlüğü (4.6, 4.7, 4.9) testleri.

Gerçek `mcp` 2.x istemcisi bellek içi taşımayla "sahte istemci" olarak sürülür; araçlar
HTTP'siz çağrılır. Yapay dava `tests/_session_yardim.py` ile kurulur; Ollama/Tesseract
gerekmez (`use_llm=False, ocr=False`). Onay YALNIZ kullanıcı kaynaklarından verilir:
testler ya `onay.onay_ver` (masaüstü uygulaması yardımcısı) ya da `EKLE_MCP_ONAY` ortam
değişkenini kullanır — MCP araçları onay VERMEZ.
"""

from __future__ import annotations

import json
from pathlib import Path

from src.mcp_server import gunluk, onay
from src.session import CaseSession
from tests._session_yardim import belge_pdf, dava_kur

#: Onaylı akışta sayfa başına en çok karakter (veri azaltma sınırı).
SINIR = 2000


# --------------------------------------------------------------- test yardımcıları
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


def sunucu_kur(oturum: CaseSession):
    """Verilen oturumu kullanan MCP sunucusu (araçlar paylaşılan oturumla çalışır)."""
    from src.mcp_server.server import olustur_server

    return olustur_server(lambda: oturum)


def dava_ac(server, dilekce: Path, klasor: Path, cikti: Path) -> dict:
    """MCP `dava_ac` aracıyla oturumu bağlar (dava kimliği bu yollardan türetilir)."""
    return arac_json(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(cikti)})


def hazir_oturum(tmp_path: Path, uzun: bool = False) -> tuple[CaseSession, object, Path]:
    """Yapay dava + analiz/karar/indeks tamamlanmış oturum ve sunucusunu kurar.

    `uzun=True` ise klasöre tek sayfası 2000 karakterden uzun yapay belge eklenir.
    """
    dilekce, klasor = dava_kur(tmp_path)
    if uzun:
        belge_pdf(klasor / "uzun_belge.pdf",
                  [f"UZUN SATIR {i:02d} " + "x" * 40 for i in range(45)])
    cikti = tmp_path / "cikti"
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, dilekce, klasor, cikti)
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    return oturum, server, cikti


def kimlik(oturum: CaseSession) -> str:
    """Oturumun dava kimliği (onay dosyası/testler için)."""
    motor = oturum.engine
    return onay.dava_kimligi(motor.petition, motor.client_folder)


def onayla(oturum: CaseSession) -> None:
    """Masaüstü uygulaması yardımcısıyla dava onayı verir (MCP araçları bunu YAPMAZ)."""
    motor = oturum.engine
    onay.onay_ver(kimlik(oturum), onay.metin_surumu(oturum), motor.output_dir)


def gorsel_alan_var_mi(veri) -> bool:
    """Çıktıda görsel/ham dosya alanı var mı (base64, resim, png ...) — özyinelemeli."""
    yasak = ("gorsel", "resim", "image", "base64", "png", "jpeg", "ham_dosya", "ham_veri")
    if isinstance(veri, dict):
        for anahtar, deger in veri.items():
            if any(parca in anahtar.lower() for parca in yasak):
                return True
            if gorsel_alan_var_mi(deger):
                return True
        return False
    if isinstance(veri, list):
        return any(gorsel_alan_var_mi(oge) for oge in veri)
    return False


# ------------------------------------------------------------------ onaysız akış
def test_onaysiz_metin_donmez(tmp_path: Path) -> None:
    """Onay yokken metin içeren alanlar boş; `onay_gerekli` bayrağı döner."""
    oturum, server, _ = hazir_oturum(tmp_path)

    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is False
    assert durum["onay_gerekli"] is True
    assert durum["onay_kaynagi"] == "yok"
    assert "dava_kimligi" not in durum and "onay_yollari" not in durum   # KUSUR-39
    assert kimlik(oturum) not in json.dumps(durum, ensure_ascii=False)
    assert "mcp_onay" not in json.dumps(durum, ensure_ascii=False)
    assert durum["sorumluluk_metni"], "sorumluluk reddi taslağı boş"
    assert durum["belge_sayisi"] == 4
    assert durum["sayfa_sayisi"] == 4
    # Araç onay VERMEZ: ikinci çağrı da onaysız kalır.
    assert arac_json(server, "veri_gonderme_onayi_iste")["onayli"] is False

    belge = oturum.engine.documents[0]
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    assert sayfa["onay_gerekli"] is True
    assert sayfa["onayli"] is False
    assert sayfa["gonderilen_karakter"] == 0
    assert sayfa["sayfalar"][0]["metin"] == ""
    assert sayfa["sayfalar"][0]["karakter"] == 0
    assert sayfa["sayfalar"][0]["tam_karakter"] == 0    # onaysız: metin/uzunluk verilmez
    assert "onay" in sayfa["mesaj"].lower()

    # Metinden türeyen alanlar da boş kalır (ek başlığı, tutarsızlık mesajı, gerekçe).
    analiz = arac_json(server, "dilekce_analiz")
    assert analiz["onay_gerekli"] is True
    assert analiz["ek_sayisi"] >= 3                  # sayı üst bilgisi döner
    assert all(e["baslik"] == "" and e["ispat_konusu"] == "" for e in analiz["ekler"])
    assert all(s["mesaj"] == "" for s in analiz["tutarsizliklar"])
    assert analiz["yabanci_atiflar"] == []
    assert "kira" not in json.dumps(analiz, ensure_ascii=False).lower()

    liste = arac_json(server, "belge_listesi")
    assert liste["onay_gerekli"] is True
    for b in liste["belgeler"]:
        for alt in b["alt_belgeler"]:      # alt belge adı metinden türetilmiş başlık DEĞİL
            if alt["tur"]:
                assert alt["ad"] == alt["tur"], alt
            else:
                assert alt["ad"].startswith("Parça "), alt

    eslesme = arac_json(server, "ek_eslestir")
    assert all(e["gerekce"] == "" for e in eslesme["eslesmeler"])

    # Onaysız akışta hiçbir metin günlüğe de yazılmaz.
    assert gunluk.satirlar(oturum.engine.output_dir) == []


def test_onaysiz_cikti_gorsel_alan_icermez(tmp_path: Path) -> None:
    """Hiçbir okuma aracı çıktısında görsel/ham dosya alanı olmaz (metin de yok)."""
    oturum, server, _ = hazir_oturum(tmp_path)
    belge = oturum.engine.documents[0]
    ciktilar = [
        arac_json(server, "klasor_tara"),
        arac_json(server, "belge_listesi"),
        arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]}),
        arac_json(server, "ek_eslestir"),
        arac_json(server, "acikta_kalanlar"),
        arac_json(server, "veri_gonderme_onayi_iste"),
    ]
    for cikti in ciktilar:
        assert not gorsel_alan_var_mi(cikti), cikti

    sayfa = ciktilar[2]["sayfalar"][0]
    assert set(sayfa) == {"sayfa", "page_index", "metin", "ocr", "karakter",
                          "tam_karakter", "kisaltildi"}, sayfa


# --------------------------------------------------------------------- onaylı akış
def test_dosyadan_onay_metni_verir(tmp_path: Path) -> None:
    """Yerel onay dosyası (masaüstü uygulaması) onayıyla metin döner."""
    oturum, server, cikti = hazir_oturum(tmp_path)
    onayla(oturum)
    assert onay.dosya_yolu(kimlik=kimlik(oturum)).is_file()

    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is True
    assert durum["onay_gerekli"] is False
    assert durum["onay_kaynagi"] == "dosya"

    kira = next(b for b in oturum.engine.documents if "kira" in b.original_name)
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": kira.id, "sayfalar": [1]})
    assert sayfa["onayli"] is True
    assert "KIRA" in sayfa["sayfalar"][0]["metin"].upper()
    assert sayfa["gonderilen_karakter"] > 0

    analiz = arac_json(server, "dilekce_analiz")
    assert analiz["onayli"] is True
    assert any(e["baslik"] for e in analiz["ekler"])


def test_ortam_degiskeni_ile_onay(tmp_path: Path, monkeypatch) -> None:
    """`EKLE_MCP_ONAY` ortam değişkeni onay kaynağı olarak kabul edilir."""
    oturum, server, _ = hazir_oturum(tmp_path)
    belge = oturum.engine.documents[0]

    onaysiz = arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    assert onaysiz["sayfalar"][0]["metin"] == ""

    monkeypatch.setenv(onay.ONAY_ORTAM_DEGISKENI, f"baska,{kimlik(oturum)}")
    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is True
    assert durum["onay_kaynagi"] == "ortam"
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    assert sayfa["sayfalar"][0]["metin"].strip(), sayfa


def test_onay_yoksa_ortam_da_gerekmez_mesaji(tmp_path: Path, monkeypatch) -> None:
    """Başka davanın onayı bu davayı açmaz (onay dava başına verilir)."""
    oturum, server, _ = hazir_oturum(tmp_path)
    monkeypatch.setenv(onay.ONAY_ORTAM_DEGISKENI, "baska-dava-kimligi")
    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is False
    belge = oturum.engine.documents[0]
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    assert sayfa["sayfalar"][0]["metin"] == ""


def test_onayli_metin_kisaltilir(tmp_path: Path) -> None:
    """Onaylı akışta sayfa başına ≤2000 karakter; uzun sayfada `kisaltildi` bayrağı."""
    oturum, server, _ = hazir_oturum(tmp_path, uzun=True)
    onayla(oturum)

    uzun = next(b for b in oturum.engine.documents if b.original_name == "uzun_belge.pdf")
    assert len(uzun.pages[0].text) > SINIR, "yapay uzun belge sınırı aşmıyor"

    sayfa = arac_json(server, "sayfa_metni", {"belge_id": uzun.id, "sayfalar": [1]})
    ozet = sayfa["sayfalar"][0]
    assert ozet["kisaltildi"] is True
    assert ozet["karakter"] <= SINIR
    assert ozet["tam_karakter"] > ozet["karakter"]
    assert ozet["metin"].startswith("UZUN SATIR 00")
    assert len(ozet["metin"]) == ozet["karakter"]
    assert sayfa["karakter_siniri"] == SINIR
    assert sayfa["gonderilen_karakter"] <= SINIR

    # Kısa sayfa kısaltılmaz.
    kira = next(b for b in oturum.engine.documents if "kira" in b.original_name)
    kisa = arac_json(server, "sayfa_metni", {"belge_id": kira.id, "sayfalar": [1]})
    assert kisa["sayfalar"][0]["kisaltildi"] is False


def test_onayli_metin_islem_gunlugune_yazilir(tmp_path: Path) -> None:
    """Her metin verilişi için tek satır günlük yazılır; METNİN KENDİSİ yazılmaz."""
    oturum, server, cikti = hazir_oturum(tmp_path, uzun=True)
    onayla(oturum)
    uzun = next(b for b in oturum.engine.documents if b.original_name == "uzun_belge.pdf")

    sayfa = arac_json(server, "sayfa_metni", {"belge_id": uzun.id, "sayfalar": [1]})
    yol = cikti / "_calisma" / gunluk.GUNLUK_DOSYA_ADI
    assert yol.is_file()
    satirlar = gunluk.satirlar(cikti)
    assert len(satirlar) == 1, satirlar
    kayit = satirlar[0]
    assert kayit["olay"] == "metin_gonderildi"
    assert kayit["dava_kimligi"] == kimlik(oturum)
    assert kayit["belge_id"] == uzun.id
    assert kayit["sayfalar"] == [1]
    assert kayit["karakter"] == sayfa["gonderilen_karakter"] > 0
    assert kayit["kisaltildi"] is True
    assert kayit["zaman"]

    ham = yol.read_text(encoding="utf-8")
    assert "UZUN SATIR" not in ham, "günlüğe metnin kendisi yazılmış"
    # Satırda metin alanı yok: yalnız sayısal/kimlik alanları.
    assert set(kayit) == {"zaman", "olay", "dava_kimligi", "belge_id",
                          "sayfalar", "karakter", "kisaltildi"}, kayit

    # İkinci metin çağrısı ikinci satırı ekler.
    arac_json(server, "sayfa_metni", {"belge_id": uzun.id, "sayfalar": [1]})
    assert len(gunluk.satirlar(cikti)) == 2


def test_onay_geri_alinabilir(tmp_path: Path) -> None:
    """Onay geri alınınca araçlar yeniden yalnız üst bilgi döner (dürüst kayıt)."""
    oturum, server, cikti = hazir_oturum(tmp_path)
    onayla(oturum)
    belge = oturum.engine.documents[0]
    assert arac_json(server, "sayfa_metni",
                     {"belge_id": belge.id, "sayfalar": [1]})["sayfalar"][0]["metin"]

    assert onay.onay_kaldir(cikti, kimlik(oturum)) is True
    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is False
    assert arac_json(server, "sayfa_metni",
                     {"belge_id": belge.id, "sayfalar": [1]})["sayfalar"][0]["metin"] == ""


def test_bozuk_onay_dosyasi_onay_sayilmaz(tmp_path: Path) -> None:
    """Bozuk ya da eksik onay dosyası onay yerine geçmez (güvenli taraf)."""
    oturum, server, cikti = hazir_oturum(tmp_path)
    yol = onay.dosya_yolu(kimlik=kimlik(oturum))
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.write_text("{bozuk json", encoding="utf-8")

    durum = arac_json(server, "veri_gonderme_onayi_iste")
    assert durum["onayli"] is False
    belge = oturum.engine.documents[0]
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    assert sayfa["sayfalar"][0]["metin"] == ""
    assert gunluk.satirlar(cikti) == []


def _metin_geliyor(server, oturum) -> bool:
    belge = oturum.engine.documents[0]
    sayfa = arac_json(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    return bool(sayfa["sayfalar"][0]["metin"])


def test_imzasiz_sahte_onay_kaydi_reddedilir(tmp_path: Path) -> None:
    """KUSUR-39: istemci kimliği bilse bile imzasız/sahte kayıt onay vermez."""
    oturum, server, _ = hazir_oturum(tmp_path)
    yol = onay.dosya_yolu(kimlik=kimlik(oturum))
    yol.parent.mkdir(parents=True, exist_ok=True)
    surum = onay.metin_surumu(oturum)
    for icerik in ({"dava_kimligi": kimlik(oturum), "metin_surumu": surum, "onayli": True, "zaman": "x"},
                   {"dava_kimligi": kimlik(oturum), "metin_surumu": surum, "onayli": True,
                    "zaman": "x", "imza": "0" * 64}):
        yol.write_text(json.dumps(icerik), encoding="utf-8")
        assert not _metin_geliyor(server, oturum), icerik


def test_onayli_dizesi_ve_eski_biçim_onay_sayilmaz(tmp_path: Path) -> None:
    """KUSUR-44: `"onayli": "hayir"` gibi dizeler ve eski `onaylar` listesi biçimi onay değildir."""
    oturum, server, _ = hazir_oturum(tmp_path)
    onayla(oturum)
    yol = onay.dosya_yolu(kimlik=kimlik(oturum))
    veri = json.loads(yol.read_text(encoding="utf-8"))
    veri["onayli"] = "hayir"
    yol.write_text(json.dumps(veri), encoding="utf-8")
    assert not _metin_geliyor(server, oturum)
    yol.write_text(json.dumps({"onaylar": [{"dava_kimligi": kimlik(oturum), "onayli": True}]}),
                   encoding="utf-8")
    assert not _metin_geliyor(server, oturum)


def test_metin_surumu_degisince_onay_duser(tmp_path: Path) -> None:
    """KUSUR-44: onaydan sonra klasöre belge eklenirse eski onay yeni belge kümesini kapsamaz."""
    oturum, server, _ = hazir_oturum(tmp_path)
    onay.onay_ver(kimlik(oturum), "eski-surum", oturum.engine.output_dir)
    assert not _metin_geliyor(server, oturum)
    onayla(oturum)
    assert _metin_geliyor(server, oturum)


def test_onaysiz_ust_bilgide_dosya_adi_ve_baslik_yok(tmp_path: Path) -> None:
    """KUSUR-46: onaysız tüm çıktılarda gerçek dosya adı/içerikten türetilmiş başlık/yerel yol yok."""
    oturum, server, _ = hazir_oturum(tmp_path)
    adlar = {b.original_name for b in oturum.engine.documents}
    metinler = [json.dumps(arac_json(server, ad), ensure_ascii=False)
                for ad in ("klasor_tara", "belge_listesi", "ek_eslestir", "acikta_kalanlar")]
    for metin in metinler:
        for ad in adlar:
            assert ad not in metin, ad


def test_onayli_gunlugu_alan_bazli_yazar(tmp_path: Path) -> None:
    """KUSUR-45: onaylı modda metin taşıyan alanlar günlüğe (sayı olarak) yazılır; metin yazılmaz."""
    oturum, server, cikti = hazir_oturum(tmp_path)
    onayla(oturum)
    arac_json(server, "dilekce_analiz")
    arac_json(server, "belge_listesi")
    kayitlar = [k for k in gunluk.satirlar(cikti) if k.get("olay") == "alanlar_gonderildi"]
    assert kayitlar and {k["arac"] for k in kayitlar} >= {"dilekce_analiz"}
    ham = (cikti / "_calisma" / gunluk.GUNLUK_DOSYA_ADI).read_text(encoding="utf-8")
    assert "Kira" not in ham and "Sözleşme" not in ham


def test_gunluk_yazilamazsa_metin_verilmez(tmp_path: Path, monkeypatch) -> None:
    """KUSUR-45: günlük yazılamazsa onaylı olsa bile sayfa metni verilmez (hata döner)."""
    oturum, server, _ = hazir_oturum(tmp_path)
    onayla(oturum)
    monkeypatch.setattr(gunluk, "metin_kaydet", lambda *a, **k: None)
    belge = oturum.engine.documents[0]
    hata, metin = arac_cagir(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    assert hata and "günlüğü" in metin, metin


def test_hatalar_turkce_ve_parametreler_aciklamali(tmp_path: Path) -> None:
    """KUSUR-47: ham pydantic/İngilizce önek yok; her parametrenin Türkçe description'ı var."""
    oturum, server, _ = hazir_oturum(tmp_path)
    for ad, arg in (("ek_ata", {"ek_no": "abc", "belge_id": "x"}), ("sayfa_metni", {"belge_id": "x"})):
        hata, metin = arac_cagir(server, ad, arg)
        assert hata and "girdi hatası" in metin, metin
        assert "pydantic" not in metin.lower() and "Error executing" not in metin, metin
    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 1, "belge_id": "x"})
    assert hata and "Error executing" not in metin, metin
    eksik = [(t.name, k) for t in server._tool_manager.list_tools()
             for k, v in t.parameters.get("properties", {}).items() if "description" not in v]
    assert not eksik, eksik


def test_onaysiz_yazma_ve_cikti_araclarinda_ad_yol_yok(tmp_path: Path) -> None:
    """KUSUR-51: onaysız modda yazma/çeviri/dışa aktarma çıktılarında gerçek ad ve yerel yol yok."""
    oturum, server, cikti = hazir_oturum(tmp_path)
    oturum.engine.matching or oturum.match()
    adlar = {b.original_name for b in oturum.engine.documents}
    u = oturum.engine.matching.unmatched_documents[0]
    ciktilar = [
        arac_json(server, "ek_ata", {"ek_no": 1, "belge_id": u.document_id}),
        arac_json(server, "disa_aktar", {"mod": "Ayrı"}),
    ]
    for c in ciktilar:
        metin = json.dumps(c, ensure_ascii=False)
        for ad in adlar:
            assert ad not in metin, (ad, metin[:300])
        assert "dosya_" in metin or "belge_" in metin or "pdf" not in metin, metin[:300]


def test_dava_ac_yol_asimlari_reddedilir(tmp_path: Path, monkeypatch) -> None:
    """KUSUR-53/54/55: UNC/\\\\?\\ önekleri, ProgramData, boş izinli kök listesi, dosya çıktı yolu."""
    from src.mcp_server import araclar
    dilekce, klasor = dava_kur(tmp_path)
    for kotu in (r"\\?\C:\Windows", r"\\localhost\C$\Windows", r"//server/share/x"):
        for ad in ("Dilekçe", "Klasör"):
            try:
                araclar._yol_denetle(kotu, ad)
            except araclar.AracHatasi:
                pass
            else:
                raise AssertionError(kotu)
    dosya = tmp_path / "dosya.txt"
    dosya.write_text("x", encoding="utf-8")
    try:
        araclar._yol_denetle(str(dosya), "Çıktı", cikti=True)
    except araclar.AracHatasi:
        pass
    else:
        raise AssertionError("dosya çıktı yolu kabul edildi")
    monkeypatch.setenv(araclar.IZINLI_KOKLER_DEGISKENI, " ; ")
    try:
        araclar._yol_denetle(str(klasor), "Klasör")
    except araclar.AracHatasi:
        pass
    else:
        raise AssertionError("boş izinli kök listesi kısıtı kaldırdı")

