"""Tek model kuralı (düşük VRAM): bir model için istek atmadan ÖNCE bellekteki öbür model boşaltılır (12.11 bulgusu).

4 GB ekran kartında qwen2.5:7b <-> bge-m3 geçişi ~38 sn sürüyor ya da süresiz takılıyordu; öbür model boşaltılınca
hemen düzeliyordu. Tümü sahte HTTP ile; gerçek Ollama / nvidia-smi gerekmez (VRAM tespiti sahtelenir).
"""

from __future__ import annotations

import pytest

from src.ai_local import ollama_client as oc

METIN = "qwen2.5:7b"
GOMME = "bge-m3"


class Sahte:
    """``oc._http`` yerine geçer; TÜM istekleri sırayla kaydeder. ``ps_hata``: /api/ps zaman aşımı verir;
    ``bosaltma_hata``: boşaltma isteği hata verir."""

    def __init__(self, yuklu=(), ps_hata=False, bosaltma_hata=False):
        self.yuklu = list(yuklu)
        self.ps_hata = ps_hata
        self.bosaltma_hata = bosaltma_hata
        self.sira: list[tuple[str, str, dict | None, float]] = []

    def __call__(self, method, path, json_body=None, timeout=300.0, base_url=""):
        self.sira.append((method, path, json_body, timeout))
        if path == "/api/ps":
            if self.ps_hata:
                raise oc.OllamaTimeoutError("ps zaman aşımı")
            return {"models": [{"name": a} for a in self.yuklu]}
        if path == "/api/generate" and "prompt" not in (json_body or {}):
            if self.bosaltma_hata:
                raise oc.OllamaUnavailableError("boşaltılamadı")
            return {"response": "", "done": True}
        if path == "/api/generate":
            return {"response": '{"ok": true}', "done": True}
        if path == "/api/embed":
            return {"embeddings": [[1.0, 0.0]] * len(json_body["input"])}
        raise AssertionError(f"beklenmeyen istek: {method} {path}")

    def olaylar(self) -> list[str]:
        """Sıralı kısa olay listesi: ps / bosalt:<model> / uret:<model> / embed:<model>."""
        cikti = []
        for _, yol, govde, _ in self.sira:
            if yol == "/api/ps":
                cikti.append("ps")
            elif yol == "/api/embed":
                cikti.append(f"embed:{govde['model']}")
            elif "prompt" in (govde or {}):
                cikti.append(f"uret:{govde['model']}")
            else:
                cikti.append(f"bosalt:{govde['model']}")
        return cikti


@pytest.fixture(autouse=True)
def _temiz(monkeypatch):
    oc.uretim_devre_kesici_sifirla()
    oc.baglanti_korumasi_sifirla()
    oc.embed_devre_kesici_sifirla()
    oc.tek_model_onbellegi_sifirla()
    monkeypatch.delenv(oc.TEK_MODEL_ORTAM, raising=False)        # conftest kapalı başlatır; burada otomatik mod sınanır
    monkeypatch.delenv(oc.TEK_MODEL_ESIK_ORTAM, raising=False)
    monkeypatch.setattr(oc, "resolve_model", lambda m: m)
    yield
    oc.baglanti_korumasi_sifirla()
    oc.uretim_devre_kesici_sifirla()
    oc.embed_devre_kesici_sifirla()
    oc.tek_model_onbellegi_sifirla()


def _kur(monkeypatch, vram=4.0, **kw) -> Sahte:
    sahte = Sahte(**kw)
    monkeypatch.setattr(oc, "_http", sahte)
    monkeypatch.setattr(oc, "gpu_bellegi_gb", lambda: vram)
    return sahte


# --------------------------------------------------------------------------- üretim yolu
def test_uretim_dusuk_vram_once_bosaltir_sonra_istek_atar(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("bge-m3:latest",))
    assert oc.generate("selam", model=METIN) == '{"ok": true}'
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", f"uret:{METIN}"]
    bosalt = sahte.sira[1]
    assert bosalt[2] == {"model": "bge-m3:latest", "keep_alive": 0}


def test_uretim_istenen_model_tek_yukluyse_hicbir_sey_yapmaz(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(METIN,))
    oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", f"uret:{METIN}"]


def test_uretim_hedef_ve_baska_model_yukluyse_yalniz_digeri_bosalir(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(METIN, "bge-m3:latest", "qwen2.5:14b"))
    oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", "bosalt:qwen2.5:14b", f"uret:{METIN}"]


def test_uretim_hicbir_sey_yuklu_degilse_bosaltma_yok(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=())
    oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", f"uret:{METIN}"]


def test_uretim_ayni_model_art_arda_cagrilinca_ps_disinda_istek_yok(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(METIN,))
    for _ in range(3):
        oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", f"uret:{METIN}"] * 3


def test_generate_json_yolu_da_kurala_tabi(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("bge-m3:latest",))
    assert oc.generate_json("selam", model=METIN) == {"ok": True}
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", f"uret:{METIN}"]


def test_uretim_yuksek_vram_bosaltmaz_ve_bugunku_gibi_davranir(monkeypatch):
    sahte = _kur(monkeypatch, vram=8.0, yuklu=("bge-m3:latest",))
    oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", f"uret:{METIN}"]            # ps: yüklü-mü denetimi (bugünkü gibi), boşaltma yok
    assert oc.tek_model_kurali_aktif() is False


def test_kisa_sureli_cagri_da_kurala_tabi_ve_bosaltma_beklemesi_sinirli(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("bge-m3:latest",))
    oc.generate("selam", model=METIN, timeout=5)
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", f"uret:{METIN}"]
    assert sahte.sira[1][3] == 5.0                               # boşaltma bekleme sınırı çağıranın süresi
    assert not isinstance(sahte.sira[2][3], oc.UretimSuresi)     # kısa yol hâlâ akışsız


def test_kisa_sureli_cagri_kural_kapaliyken_ps_bile_atmaz(monkeypatch):
    sahte = _kur(monkeypatch, vram=8.0, yuklu=("bge-m3:latest",))
    oc.generate("selam", model=METIN, timeout=5)
    assert sahte.olaylar() == [f"uret:{METIN}"]


def test_ps_alinamazsa_bosaltma_atlanir_istek_yine_gider(monkeypatch):
    sahte = _kur(monkeypatch, ps_hata=True)
    assert oc.generate("selam", model=METIN) == '{"ok": true}'
    assert sahte.olaylar() == ["ps", f"uret:{METIN}"]
    # ps alınamazsa "yüklü değil" sayılır -> uzun (yükleme) ilk-parça sınırı
    uretim = sahte.sira[-1][3]
    assert uretim.ilk_parca == oc._ilk_parca_siniri(METIN, len("selam"), yuklu=False)


def test_bosaltma_hatasi_sessizce_atlanir(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("bge-m3:latest",), bosaltma_hata=True)
    assert oc.generate("selam", model=METIN) == '{"ok": true}'
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", f"uret:{METIN}"]


def test_ilk_parca_siniri_bosaltmadan_onceki_duruma_gore(monkeypatch):
    # Hedef zaten yüklüyse kısa sınır; değilse (öbür model boşaltılsa da) uzun yükleme sınırı.
    sahte = _kur(monkeypatch, yuklu=(METIN, "bge-m3:latest"))
    oc.generate("selam", model=METIN)
    assert sahte.sira[-1][3].ilk_parca == oc._ilk_parca_siniri(METIN, len("selam"), yuklu=True)
    sahte2 = _kur(monkeypatch, yuklu=("bge-m3:latest",))
    oc.generate("selam", model=METIN)
    assert sahte2.sira[-1][3].ilk_parca == oc._ilk_parca_siniri(METIN, len("selam"), yuklu=False)


# --------------------------------------------------------------------------- gömme yolu
def test_gomme_dusuk_vram_once_metin_modelini_bosaltir(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(METIN,))
    assert oc.embed(["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]]
    assert sahte.olaylar() == ["ps", f"bosalt:{METIN}", f"embed:{GOMME}"]
    assert sahte.sira[-1][3] == oc.EMBED_YUKLEME_ZAMAN_ASIMI     # hedef yüklü değildi -> uzun yükleme sınırı


def test_gomme_hedef_tek_yukluyse_bosaltma_yok_ve_kisa_sinir(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=("bge-m3:latest",))
    oc.embed(["a"])
    assert sahte.olaylar() == ["ps", f"embed:{GOMME}"]
    assert sahte.sira[-1][3] == oc.EMBED_TIMEOUT


def test_gomme_cok_parcali_girdide_ps_ve_bosaltma_yalniz_bir_kez(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(METIN,))
    oc.embed(["x"] * (oc.EMBED_PARCA + 3))
    assert sahte.olaylar() == ["ps", f"bosalt:{METIN}", f"embed:{GOMME}", f"embed:{GOMME}"]


def test_gomme_yuksek_vram_bosaltmaz(monkeypatch):
    sahte = _kur(monkeypatch, vram=12.0, yuklu=(METIN,))
    oc.embed(["a"])
    assert sahte.olaylar() == ["ps", f"embed:{GOMME}"]


def test_gomme_acik_zaman_asimi_ezilmez_ama_kural_yine_uygulanir(monkeypatch):
    sahte = _kur(monkeypatch, yuklu=(METIN,))
    oc.embed(["a"], timeout=7.5)
    assert sahte.olaylar() == ["ps", f"bosalt:{METIN}", f"embed:{GOMME}"]
    assert sahte.sira[-1][3] == 7.5


def test_gomme_acik_zaman_asimi_kural_kapaliyken_ps_atmaz(monkeypatch):
    sahte = _kur(monkeypatch, vram=12.0, yuklu=(METIN,))
    oc.embed(["a"], timeout=7.5)
    assert sahte.olaylar() == [f"embed:{GOMME}"]


# --------------------------------------------------------------------------- kapatma / zorlama / tespit edilemedi
def test_tespit_edilemezse_kural_uygulanir(monkeypatch):
    sahte = _kur(monkeypatch, vram=None, yuklu=("bge-m3:latest",))
    assert oc.tek_model_kurali_aktif() is True
    oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", f"uret:{METIN}"]


@pytest.mark.parametrize("deger", ["0", "false", "off", "hayır", "kapali"])
def test_ortam_degiskeni_kurali_kapatir(monkeypatch, deger):
    monkeypatch.setenv(oc.TEK_MODEL_ORTAM, deger)
    sahte = _kur(monkeypatch, vram=4.0, yuklu=("bge-m3:latest",))
    assert oc.tek_model_kurali_aktif() is False
    oc.generate("selam", model=METIN)
    oc.embed(["a"])
    assert not [o for o in sahte.olaylar() if o.startswith("bosalt")]


def test_ortam_degiskeni_kurali_yuksek_vramde_de_zorlar(monkeypatch):
    monkeypatch.setenv(oc.TEK_MODEL_ORTAM, "1")
    sahte = _kur(monkeypatch, vram=24.0, yuklu=("bge-m3:latest",))
    oc.generate("selam", model=METIN)
    assert sahte.olaylar() == ["ps", "bosalt:bge-m3:latest", f"uret:{METIN}"]


def test_esik_ortam_degiskeniyle_ayarlanir(monkeypatch):
    monkeypatch.setattr(oc, "gpu_bellegi_gb", lambda: 8.0)
    assert oc.tek_model_kurali_aktif() is False                  # 8 GB >= 6 GB
    monkeypatch.setenv(oc.TEK_MODEL_ESIK_ORTAM, "10")
    assert oc.tek_model_kurali_aktif() is True                   # 8 GB < 10 GB
    monkeypatch.setenv(oc.TEK_MODEL_ESIK_ORTAM, "saçma")
    assert oc.tek_model_kurali_aktif() is False                  # geçersiz değer -> varsayılan eşik


def test_varsayilan_esik_6_gb():
    assert oc.TEK_MODEL_VRAM_ESIGI_GB == 6.0


# --------------------------------------------------------------------------- VRAM tespiti
@pytest.fixture
def _tespit(monkeypatch):
    monkeypatch.setattr(oc.sysinfo, "_hw_cache", None)
    return monkeypatch


def test_tespit_nvidia_smi(_tespit):
    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", lambda: ("RTX 3050 Ti", 4.0))
    assert oc._gpu_bellegi_hesapla() == 4.0


def test_tespit_hazir_donanim_profilini_kullanir(_tespit):
    _tespit.setattr(oc.sysinfo, "_hw_cache", oc.sysinfo.HardwareInfo(gpu_name="X", gpu_vram_gb=8.0))

    def olmamali():
        raise AssertionError("nvidia-smi yeniden çağrılmamalı")

    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", olmamali)
    assert oc._gpu_bellegi_hesapla() == 8.0


def test_tespit_windows_wmi_adapterram(_tespit):
    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", lambda: ("", 0.0))
    _tespit.setattr(oc.plat, "mac_mu", lambda: False)
    _tespit.setattr(oc.plat, "windows_mu", lambda: True)
    _tespit.setattr(oc.sysinfo, "_run", lambda args, timeout=8.0: "1073741824,134217728\r\n")
    assert oc._gpu_bellegi_hesapla() == pytest.approx(1.0)


def test_tespit_wmi_4gb_tavanina_takilirsa_belirsiz_none(_tespit):
    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", lambda: ("", 0.0))
    _tespit.setattr(oc.plat, "mac_mu", lambda: False)
    _tespit.setattr(oc.plat, "windows_mu", lambda: True)
    _tespit.setattr(oc.sysinfo, "_run", lambda args, timeout=8.0: "4293918720\r\n")
    assert oc._gpu_bellegi_hesapla() is None


def test_tespit_komut_basarisizsa_none(_tespit):
    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", lambda: ("", 0.0))
    _tespit.setattr(oc.plat, "mac_mu", lambda: False)
    _tespit.setattr(oc.plat, "windows_mu", lambda: True)
    _tespit.setattr(oc.sysinfo, "_run", lambda args, timeout=8.0: None)
    assert oc._gpu_bellegi_hesapla() is None


def test_tespit_nvidia_smi_hata_verirse_yedege_duser(_tespit):
    def patla():
        raise RuntimeError("nvidia-smi bozuk")

    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", patla)
    _tespit.setattr(oc.plat, "mac_mu", lambda: False)
    _tespit.setattr(oc.plat, "windows_mu", lambda: False)
    assert oc._gpu_bellegi_hesapla() is None


def test_tespit_mac_birlesik_bellek_sistem_ramidir(_tespit):
    _tespit.setattr(oc.sysinfo, "_nvidia_gpu", lambda: ("", 0.0))
    _tespit.setattr(oc.plat, "mac_mu", lambda: True)
    _tespit.setattr(oc.donanim, "apple_silicon_mu", lambda calistir: True)
    _tespit.setattr(oc.sysinfo, "_ram_gb", lambda: 16.0)
    assert oc._gpu_bellegi_hesapla() == 16.0


def test_sonuc_surec_basina_bir_kez_hesaplanir(monkeypatch):
    sayac = []

    def hesapla():
        sayac.append(1)
        return 4.0

    monkeypatch.setattr(oc, "_gpu_bellegi_hesapla", hesapla)
    assert oc.gpu_bellegi_gb() == 4.0 and oc.gpu_bellegi_gb() == 4.0
    assert len(sayac) == 1


def test_none_sonucu_da_onbellege_alinir(monkeypatch):
    sayac = []

    def hesapla():
        sayac.append(1)
        return None

    monkeypatch.setattr(oc, "_gpu_bellegi_hesapla", hesapla)
    assert oc.gpu_bellegi_gb() is None and oc.gpu_bellegi_gb() is None
    assert len(sayac) == 1
