"""Donanıma göre model seçimi (src/ai_local/model_secimi.py) testleri.

Gerçek donanım sorgusu ve Ollama gerekmez: `sec` saf fonksiyondur, `HardwareInfo` elle kurulur.
"""

from __future__ import annotations

import pytest

from src.ai_local import model_secimi as ms
from src.ai_local import ollama_client as oc
from src.sysinfo import HardwareInfo


def _hw(ram: float = 16.0, vram: float = 0.0) -> HardwareInfo:
    """Yapay donanım: vram > 0 ise NVIDIA kartı var."""
    return HardwareInfo(cpu_name="yapay", cores=10, threads=12, ram_gb=ram,
                        gpu_name="NVIDIA GeForce RTX 3060" if vram > 0 else "", gpu_vram_gb=vram)


# ------------------------------------------------------------------ karar tablosunun satırları
def test_tablo_gpu_tam_sigar_buyuk_model():
    """Ekran kartı >= 10 GB -> hakem büyük model (RAM ne olursa olsun); çeviri KARAR 1 gereği küçük."""
    s = ms.sec(_hw(ram=16.0, vram=12.0), bos_ram_gb=30.0)
    assert s.ceviri == ms.MODEL_KUCUK
    assert s.hakem == ms.MODEL_BUYUK
    assert s.hizli_mod is False
    assert s.neden


def test_tablo_kismi_gpu_bol_ram_buyuk_model():
    """NVIDIA 6-10 GB + RAM >= 24 GB -> hakem büyük model; çeviri küçük kalır (KARAR 1)."""
    s = ms.sec(_hw(ram=32.0, vram=8.0), bos_ram_gb=30.0)
    assert (s.ceviri, s.hakem, s.hizli_mod) == (ms.MODEL_KUCUK, ms.MODEL_BUYUK, False)


def test_tablo_kismi_gpu_az_ram_kucuk_model():
    """NVIDIA 6-10 GB + RAM < 24 GB -> küçük model."""
    s = ms.sec(_hw(ram=16.0, vram=8.0), bos_ram_gb=20.0)
    assert (s.ceviri, s.hakem) == (ms.MODEL_KUCUK, ms.MODEL_KUCUK)
    assert s.hizli_mod is True


def test_tablo_ekran_karti_yok_kucuk_model():
    """Ekran kartı yok -> RAM ne olursa olsun küçük model (64 GB RAM bile büyük modele yetmez)."""
    s = ms.sec(_hw(ram=64.0), bos_ram_gb=60.0)
    assert (s.ceviri, s.hizli_mod) == (ms.MODEL_KUCUK, True)


def test_tablo_kucuk_kart_islemci_sayilir():
    """6 GB altı kart işlemci gibi sayılır (4 GB kart + 32 GB RAM -> küçük)."""
    s = ms.sec(_hw(ram=32.0, vram=4.0), bos_ram_gb=30.0)
    assert s.ceviri == ms.MODEL_KUCUK


# ------------------------------------------------------------------ sınır değerleri
@pytest.mark.parametrize("vram, ram, beklenen", [
    (10.0, 8.0, ms.MODEL_BUYUK),    # tam 10 GB kart: tam sığan sınıf
    (9.99, 23.9, ms.MODEL_KUCUK),   # tam altı: kısmi sınıf, RAM yetmiyor
    (9.99, 24.0, ms.MODEL_BUYUK),   # tam 24 GB RAM: kısmi sınıfta büyük modele yeter
    (6.0, 16.0, ms.MODEL_KUCUK),    # tam 6 GB kart: kısmi sınıfa girer, RAM az
    (6.0, 24.0, ms.MODEL_BUYUK),    # tam 6 GB kart + tam 24 GB RAM
    (5.99, 64.0, ms.MODEL_KUCUK),   # 6 GB altı: işlemci sayılır
])
def test_sinir_degerleri(vram, ram, beklenen):
    """Sınır değerleri tablo satırlarını (hakem modeli) belirler; çeviri D7m'den sonra hep küçük."""
    s = ms.sec(_hw(ram=ram, vram=vram), bos_ram_gb=100.0)
    assert s.hakem == beklenen
    assert s.ceviri == ms.MODEL_KUCUK


# ------------------------------------------------------------------ çalışma anı bellek koruması
def test_bellek_korumasi_buyuk_modelden_kucuge_duser():
    """Büyük model seçilmişken boş bellek 9,9 + 2 = 11,9 GB altındaysa bu çalıştırmada küçük model."""
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=5.0)
    assert (s.ceviri, s.hizli_mod) == (ms.MODEL_KUCUK, True)
    assert "hızlı moda geçildi" in s.neden


@pytest.mark.parametrize("bos", [11.9, 12.0, 40.0])
def test_bellek_korumasi_sinirda_uygulanmaz(bos):
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=bos)
    assert s.hakem == ms.MODEL_BUYUK


@pytest.mark.parametrize("bos", [None, 0.0, -1.0])
def test_bellek_bilinmiyorsa_koruma_uygulanmaz(bos):
    """Boş bellek bilinmiyorsa yanlış yere düşülmez (yanlış uyarı verilmez)."""
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=bos)
    assert s.hakem == ms.MODEL_BUYUK
    assert s.hizli_mod is False


def test_bellek_korumasi_kucuk_modelde_degisiklik_yapmaz():
    s = ms.sec(_hw(ram=16.0), bos_ram_gb=3.0)
    assert (s.ceviri, s.hizli_mod) == (ms.MODEL_KUCUK, True)
    assert "hızlı moda geçildi" not in s.neden


# ------------------------------------------------------------------ tercihler
def test_tercih_hizli_her_donanımda_kucuk_model():
    s = ms.sec(_hw(ram=64.0, vram=24.0), bos_ram_gb=60.0, tercih="hizli")
    assert (s.ceviri, s.hakem, s.hizli_mod) == (ms.MODEL_KUCUK, ms.MODEL_KUCUK, True)
    assert "Hızlı mod seçildi" in s.neden


def test_tercih_yuksek_ekran_kartinda_buyuk_model():
    s = ms.sec(_hw(ram=16.0, vram=8.0), bos_ram_gb=30.0, tercih="yuksek")
    assert (s.ceviri, s.hizli_mod) == (ms.MODEL_BUYUK, False)


@pytest.mark.parametrize("ram, beklenen", [(20.0, ms.MODEL_BUYUK), (19.9, ms.MODEL_KUCUK)])
def test_tercih_yuksek_islemcide_yalniz_20gb_ram_ile(ram, beklenen):
    """İşlemcide 'yüksek kalite' yalnız RAM >= 20 GB ise izinli; değilse otomatik seçim + gerekçe."""
    s = ms.sec(_hw(ram=ram), bos_ram_gb=40.0, tercih="yuksek")
    assert s.ceviri == beklenen
    if beklenen == ms.MODEL_KUCUK:
        assert "uygun değil" in s.neden


def test_tercih_yuksek_korumaya_takilirsa_hizli_moda_duser():
    """'Yüksek kalite' seçilse bile boş bellek yetmiyorsa bu çalıştırmada küçük model."""
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=6.0, tercih="yuksek")
    assert (s.ceviri, s.hizli_mod) == (ms.MODEL_KUCUK, True)


@pytest.mark.parametrize("tercih", ["", "bilinmeyen", None, "OTOMATIK"])
def test_bilinmeyen_tercih_otomatik_sayilir(tercih):
    s = ms.sec(_hw(ram=16.0), bos_ram_gb=20.0, tercih=tercih)
    assert (s.ceviri, s.hizli_mod) == (ms.MODEL_KUCUK, True)
    assert s.neden


# ------------------------------------------------------------------ kurulu model
def test_kurulu_olmayan_modele_duser():
    """Seçilen büyük model kurulu değilse küçük modele düşülür ve gerekçe yazılır."""
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=30.0, kurulu={ms.MODEL_KUCUK})
    assert (s.ceviri, s.hakem) == (ms.MODEL_KUCUK, ms.MODEL_KUCUK)
    assert "kurulu değil" in s.neden


def test_kucuk_model_kurulu_degilse_buyuge_gecer():
    s = ms.sec(_hw(ram=16.0), bos_ram_gb=20.0, kurulu={ms.MODEL_BUYUK})
    assert s.ceviri == ms.MODEL_BUYUK
    assert "kurulu değil" in s.neden


def test_iki_model_de_kurulu_degilse_secim_korunur():
    """Hiçbiri kurulu değilse seçim değişmez; yedek yol çağıran tarafta (yerel yapay zekâsız)."""
    s = ms.sec(_hw(ram=16.0), bos_ram_gb=20.0, kurulu={"bge-m3"})
    assert s.ceviri == ms.MODEL_KUCUK
    assert "kurulu görünmüyor" in s.neden


def test_kurulu_bilgisi_yoksa_denetim_yapilmaz():
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=30.0, kurulu=None)
    assert (s.ceviri, s.hakem) == (ms.MODEL_KUCUK, ms.MODEL_BUYUK)
    assert "kurulu" not in s.neden


def test_kurulu_listesi_bos_ise_denetim_yapilmaz():
    """Ollama yanıt vermediğinde liste boş gelir; bu 'hiç model yok' demek değildir."""
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=30.0, kurulu=set())
    assert s.hakem == ms.MODEL_BUYUK


# ------------------------------------------------------------------ ölçüm geri bildirimi
def test_olculen_dusuk_hiz_hizli_mod_onerir():
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=30.0, olculen_14b_tps=3.5)
    assert s.hakem == ms.MODEL_BUYUK      # büyük model eşleştirmede (KARAR 2)
    assert "hızlı mod önerilir" in s.neden


@pytest.mark.parametrize("hiz", [4.0, 6.5])
def test_yeterli_hiz_oneri_uretmez(hiz):
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=30.0, olculen_14b_tps=hiz)
    assert "önerilir" not in s.neden


def test_kucuk_modelde_olcum_notu_eklenmez():
    s = ms.sec(_hw(ram=16.0), bos_ram_gb=20.0, olculen_14b_tps=1.0)
    assert "önerilir" not in s.neden


# ------------------------------------------------------------------ gerekçe metni ve yardımcı
@pytest.mark.parametrize("hw, kwargs", [
    (_hw(ram=32.0, vram=12.0), {}),
    (_hw(ram=16.0, vram=8.0), {}),
    (_hw(ram=16.0), {}),
    (_hw(ram=64.0), {"tercih": "hizli"}),
    (_hw(ram=24.0), {"tercih": "yuksek"}),
    (_hw(ram=32.0, vram=12.0), {"bos_ram_gb": 3.0}),
    (_hw(ram=32.0, vram=12.0), {"kurulu": {ms.MODEL_KUCUK}}),
    (_hw(ram=16.0), {"kurulu": {"bge-m3"}}),
    (_hw(ram=32.0, vram=12.0), {"olculen_14b_tps": 2.0}),
])
def test_neden_metni_turkce_ve_model_adi_icermez(hw, kwargs):
    """Kullanıcıya gösterilen gerekçe teknik model adı içermez; Türkçe karakterli düz cümledir."""
    s = ms.sec(hw, bos_ram_gb=kwargs.pop("bos_ram_gb", 30.0), **kwargs)
    kucuk = s.neden.lower()
    assert s.neden and s.neden[0].isupper() and s.neden.endswith(".")
    for yasak in ("qwen", "14b", "7b", "gguf", "token", "vram", "llm"):
        assert yasak not in kucuk
    assert any(c in s.neden for c in "çğıöşüÇĞİÖŞÜ")


def test_model_gb_yardimcisi():
    assert ms.model_gb(ms.MODEL_BUYUK) == pytest.approx(9.9)
    assert ms.model_gb(ms.MODEL_KUCUK) == pytest.approx(5.5)
    # Bilinmeyen ad: temkinli davranıp büyük modelin boyutu varsayılır.
    assert ms.model_gb("baska-model") == pytest.approx(ms.MODEL_GB_BUYUK)


def test_sec_istisna_uretmez():
    """Bozuk girdiler (eksik alan, saçma değerler) istisna değil makul seçim üretir."""
    class _Bos:
        pass

    s = ms.sec(_Bos(), bos_ram_gb="bilinmiyor", tercih="???", kurulu=["", " "],
               olculen_14b_tps="hızlı")
    assert s.ceviri == ms.MODEL_KUCUK
    assert isinstance(s.ceviri, str) and isinstance(s.neden, str)


def test_sec_model_secimi_dondurur():
    s = ms.sec(_hw(ram=16.0), bos_ram_gb=20.0)
    assert isinstance(s, ms.ModelSecimi)
    with pytest.raises(Exception):
        s.ceviri = "x"  # frozen dataclass: seçim sonradan değiştirilemez


# ------------------------------------------------------------------ D7m (12a): KARAR 1 / KARAR 2
@pytest.mark.parametrize("hw", [
    _hw(ram=64.0, vram=24.0),   # güçlü ekran kartı
    _hw(ram=32.0, vram=8.0),    # kısmi kart + bol RAM
    _hw(ram=16.0),              # işlemci
])
@pytest.mark.parametrize("tercih", ["otomatik", "hizli"])
def test_ceviri_modeli_her_makinede_kucuk(hw, tercih):
    """KARAR 1 (D10 sonrası): otomatik ve hızlı tercihte çeviri modeli HER makinede küçük model."""
    s = ms.sec(hw, bos_ram_gb=60.0, tercih=tercih)
    assert s.ceviri == ms.MODEL_KUCUK


def test_hakem_modeli_tabloya_gore_secilir():
    """KARAR 2 (hakem tabloya göre): güçlü kartta büyük, kısmi kart/işlemcide küçük."""
    guclu = ms.sec(_hw(ram=16.0, vram=12.0), bos_ram_gb=30.0)
    assert (guclu.ceviri, guclu.hakem, guclu.hizli_mod) == (ms.MODEL_KUCUK, ms.MODEL_BUYUK, False)
    kismi = ms.sec(_hw(ram=16.0, vram=8.0), bos_ram_gb=30.0)
    assert (kismi.ceviri, kismi.hakem, kismi.hizli_mod) == (ms.MODEL_KUCUK, ms.MODEL_KUCUK, True)
    islemci = ms.sec(_hw(ram=64.0), bos_ram_gb=60.0)
    assert (islemci.ceviri, islemci.hakem) == (ms.MODEL_KUCUK, ms.MODEL_KUCUK)


def test_yuksek_kalite_iki_modeli_de_buyuk_yapar():
    """Tablodaki 14B satırları artık yalnız "Yüksek kalite"nin izin koşulu (KARAR 1 + KARAR 2)."""
    s = ms.sec(_hw(ram=32.0, vram=12.0), bos_ram_gb=40.0, tercih="yuksek")
    assert (s.ceviri, s.hakem, s.hizli_mod) == (ms.MODEL_BUYUK, ms.MODEL_BUYUK, False)
    # Donanım izin vermiyorsa ikisi de küçük kalır ve gerekçe yazılır.
    k = ms.sec(_hw(ram=16.0), bos_ram_gb=40.0, tercih="yuksek")
    assert (k.ceviri, k.hakem) == (ms.MODEL_KUCUK, ms.MODEL_KUCUK)
    assert "uygun değil" in k.neden


# ------------------------------------------------------------------ çağrı noktası (D7i-1)
# ollama_client.aktif_model_secimi: donanım/Ollama sorgusu burada taklit edilir, gerçek sorgu yapılmaz.


@pytest.fixture
def _secim_temizle(monkeypatch):
    """Model seçimi önbelleğini ve kalite tercihini test öncesi/sonrası temiz tutar."""
    monkeypatch.setattr(oc, "_secim_onbellegi", [])
    monkeypatch.setattr(oc, "_ceviri_kalite", ms.TERCIH_OTOMATIK)
    yield


def _sahte_ortam(monkeypatch, vram=12.0, ram=16.0, bos=30.0, kurulu=(), hiz=10.0):
    """sysinfo + Ollama çağrılarını yapay değerlerle değiştirir (gerçek donanım/Ollama sorgusu yok)."""
    monkeypatch.setattr(oc.sysinfo, "hardware_profile", lambda refresh=False: _hw(ram=ram, vram=vram))
    monkeypatch.setattr(oc.sysinfo, "_avail_ram_gb", lambda: bos)
    monkeypatch.setattr(oc, "list_models", lambda timeout=5.0: list(kurulu))
    monkeypatch.setattr(oc.sysinfo, "measured_tokens_per_sec", lambda model=None: hiz)


def test_aktif_model_donanima_gore_secilir(monkeypatch, _secim_temizle):
    """Ekran kartı büyük modeli tam sığdırıyorsa hakem büyük, çeviri KARAR 1 gereği küçük model olur."""
    _sahte_ortam(monkeypatch, vram=12.0)
    assert oc.active_translation_model() == ms.MODEL_KUCUK
    assert oc.active_verify_model() == ms.MODEL_BUYUK
    # İkinci çağrı önbellekten gelir (donanım yeniden sorgulanmaz).
    ilk = oc.aktif_model_secimi()
    monkeypatch.setattr(oc.sysinfo, "hardware_profile", lambda refresh=False: pytest.fail("önbellek kullanılmalı"))
    assert oc.aktif_model_secimi() == ilk


def test_secim_hatasinda_sabit_modeller(monkeypatch, _secim_temizle):
    """Donanım bilgisi okunamazsa seçim istisna üretmez; eski sabit modellere düşer."""
    def patla(refresh=False):
        raise RuntimeError("donanım okunamadı")

    monkeypatch.setattr(oc.sysinfo, "hardware_profile", patla)
    assert oc.active_translation_model() == oc.TRANSLATION_MODEL
    assert oc.active_verify_model() == oc.VERIFY_MODEL


def test_set_ceviri_kalite_onbellegi_temizler(monkeypatch, _secim_temizle):
    """Tercih değişince önbellek temizlenir ve yeni tercih seçime yansır."""
    _sahte_ortam(monkeypatch, vram=12.0)
    assert oc.active_verify_model() == ms.MODEL_BUYUK      # otomatik: hakem büyük (KARAR 2)
    assert oc._secim_onbellegi, "ilk seçim önbelleğe yazılmalı"
    oc.set_ceviri_kalite("hizli")
    try:
        assert oc.ceviri_kalite() == ms.TERCIH_HIZLI
        assert oc._secim_onbellegi == [], "tercih değişince önbellek temizlenmeli"
        assert oc.active_translation_model() == ms.MODEL_KUCUK
        assert oc.active_verify_model() == ms.MODEL_KUCUK   # hızlıda hakem de küçük
    finally:
        oc.set_ceviri_kalite(ms.TERCIH_OTOMATIK)


def test_ollama_kapaliysa_kurulu_denetimi_atlanir(monkeypatch, _secim_temizle):
    """Ollama'ya ulaşılamıyorsa kurulu model listesi sorgulanmaz (kurulu=None ile seçilir)."""
    _sahte_ortam(monkeypatch, vram=12.0)

    def kapali(timeout=5.0):
        raise oc.OllamaUnavailableError("kapalı")

    monkeypatch.setattr(oc, "list_models", kapali)
    gorulen = {}

    def sahte_sec(hw, bos_ram_gb=None, tercih=ms.TERCIH_OTOMATIK, kurulu=None, olculen_14b_tps=None):
        gorulen.update(kurulu=kurulu, bos_ram_gb=bos_ram_gb, tercih=tercih)
        return ms.ModelSecimi(ms.MODEL_BUYUK, ms.MODEL_BUYUK, "yapay seçim", False)

    monkeypatch.setattr(ms, "sec", sahte_sec)
    assert oc.active_translation_model() == ms.MODEL_BUYUK
    assert gorulen["kurulu"] is None, "Ollama kapalıyken kurulu model denetimi atlanmalı"
    assert gorulen["bos_ram_gb"] == pytest.approx(30.0)
