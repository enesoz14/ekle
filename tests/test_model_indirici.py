"""`src/ai_local/model_indirici.py`: gerekli/eksik modeller, sunucu başlatma, ilerleme birleştirme, kalan süre, yeniden deneme.
Ollama ve alt süreç taklit edilir; ağ yok."""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import pytest

from src import ayarlar
from src.ai_local import model_indirici as mi
from src.ai_local import ollama_client as oc

GB = 1_000_000_000


@pytest.fixture(autouse=True)
def ayar_klasoru(tmp_path, monkeypatch):
    monkeypatch.setenv(ayarlar.AYAR_KLASORU_DEGISKENI, str(tmp_path / "ayar"))
    monkeypatch.setattr(mi, "DENEME_ARASI_BEKLEME", 0.0)
    return tmp_path / "ayar"


# --------------------------------------------------------------------------- gerekli / eksik / toplam
def test_gerekli_modeller_ayara_gore_degisir():
    assert mi.gerekli_modeller() == [oc.ANALYSIS_MODEL, oc.DEFAULT_EMBED_MODEL]
    ayarlar.yaz("yz_buyuk_model", True)
    assert mi.gerekli_modeller() == [oc.ANALYSIS_MODEL, oc.DEFAULT_EMBED_MODEL, oc.TRANSLATION_MODEL]
    ayarlar.yaz("yz_buyuk_model", False)
    assert oc.TRANSLATION_MODEL not in mi.gerekli_modeller()


def test_eksik_modeller_kurulu_olanlari_ayiklar(monkeypatch):
    monkeypatch.setattr(oc, "model_available", lambda m, timeout=5.0: m == "bge-m3")
    assert mi.eksik_modeller(["qwen2.5:7b", "bge-m3"]) == ["qwen2.5:7b"]
    assert mi.eksik_modeller() == ["qwen2.5:7b"]                 # verilmezse gerekli_modeller()


def test_toplam_gb():
    assert mi.toplam_gb(["qwen2.5:7b", "bge-m3"]) == pytest.approx(5.9)
    assert mi.toplam_gb(["qwen2.5:7b", "bge-m3", "qwen2.5:14b"]) == pytest.approx(14.9)
    assert mi.toplam_gb([]) == 0.0
    assert mi.YAKLASIK_GB == {"qwen2.5:7b": 4.7, "bge-m3": 1.2, "qwen2.5:14b": 9.0}


# --------------------------------------------------------------------------- kalan süre metni
@pytest.mark.parametrize("sn,beklenen", [
    (None, ""),
    (0, "1 dakikadan az kaldı"),
    (59.9, "1 dakikadan az kaldı"),
    (60, "yaklaşık 1 dk kaldı"),
    (61, "yaklaşık 2 dk kaldı"),                # yukarı yuvarla
    (360, "yaklaşık 6 dk kaldı"),
    (90 * 60, "yaklaşık 90 dk kaldı"),
    (90 * 60 + 1, "yaklaşık 1 sa 31 dk kaldı"),
    (3 * 3600 + 20 * 60, "yaklaşık 3 sa 20 dk kaldı"),
    (2 * 3600 + 1, "yaklaşık 2 sa 1 dk kaldı"),
])
def test_kalan_sure_metni(sn, beklenen):
    assert mi.kalan_sure_metni(sn) == beklenen


# --------------------------------------------------------------------------- hız ölçer
def test_hiz_olcer_kayan_pencere():
    t = [0.0]
    o = mi.HizOlcer(pencere_sn=15, saat=lambda: t[0])
    assert o.hiz() is None
    o.ekle(0)
    assert o.hiz() is None                       # tek örnek
    t[0] = 0.5
    o.ekle(50)
    assert o.hiz() is None                       # 1 sn'den kısa ölçüm
    t[0] = 10.0
    o.ekle(1000)
    assert o.hiz() == pytest.approx(100.0)       # 1000 bayt / 10 sn
    # 30 sn sonra hız 10 kat artar: yalnız son ~15 sn sayılır
    for sn in range(11, 41):
        t[0] = float(sn)
        o.ekle(1000 + (sn - 10) * 1000 if sn > 25 else 1000 + (sn - 10) * 100)
    hiz = o.hiz()
    assert hiz is not None and hiz > 300         # eski yavaş döneme (100 B/sn) yapışmaz


# --------------------------------------------------------------------------- sunucu hazırlama
class SahtePopen:
    cagrilar: list = []

    def __init__(self, args, **kw):
        SahtePopen.cagrilar.append((args, kw))


@pytest.fixture
def popen(monkeypatch):
    SahtePopen.cagrilar = []
    monkeypatch.setattr(mi, "_Popen", SahtePopen)
    monkeypatch.setattr(mi, "_sunucu_sureci", None)      # test sonunda eski değerine döner
    return SahtePopen


def test_sunucu_yanit_veriyorsa_surec_baslatilmaz(monkeypatch, popen):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)
    assert mi.sunucuyu_hazirla() is True
    assert popen.cagrilar == []


def test_sunucu_yok_ikili_yoksa_false_ve_surec_yok(monkeypatch, popen, tmp_path):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)
    monkeypatch.setattr(mi.yollar, "ollama_ikili_adaylari", lambda: [tmp_path / "yok" / "ollama.exe"])
    assert mi.sunucuyu_hazirla(bekle_sn=0) is False
    assert popen.cagrilar == []


def test_sunucu_yok_ikili_varsa_pencresiz_serve_baslatilir(monkeypatch, popen, tmp_path):
    ikili = tmp_path / "ollama.exe"
    ikili.write_bytes(b"x")
    yanitlar = iter([False, False, True])
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: next(yanitlar))
    monkeypatch.setattr(mi.yollar, "ollama_ikili_adaylari", lambda: [tmp_path / "once.exe", ikili])
    monkeypatch.setattr(mi, "BEKLEME_ARALIGI", 0.0)
    monkeypatch.setattr(mi, "tur", lambda: "windows")
    monkeypatch.setattr(mi.sistem, "gizli_surec_bayraklari", lambda: 0x08000000)
    assert mi.sunucuyu_hazirla(bekle_sn=5) is True
    assert len(popen.cagrilar) == 1
    args, kw = popen.cagrilar[0]
    assert args == [str(ikili), "serve"]              # "ollama app.exe" değil; yalnız serve
    assert kw["stdin"] == kw["stdout"] == kw["stderr"] == subprocess.DEVNULL
    assert kw["close_fds"] is True
    assert kw["creationflags"] & 0x08000000           # CREATE_NO_WINDOW
    assert kw["creationflags"] & mi.DETACHED_PROCESS


def test_sunucu_baslatilir_ama_yanit_gelmezse_false(monkeypatch, popen, tmp_path):
    ikili = tmp_path / "ollama.exe"
    ikili.write_bytes(b"x")
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)
    monkeypatch.setattr(mi.yollar, "ollama_ikili_adaylari", lambda: [ikili])
    monkeypatch.setattr(mi, "BEKLEME_ARALIGI", 0.0)
    assert mi.sunucuyu_hazirla(bekle_sn=0) is False
    assert len(popen.cagrilar) == 1


def test_popen_hatasi_false(monkeypatch, tmp_path):
    ikili = tmp_path / "ollama.exe"
    ikili.write_bytes(b"x")

    def patla(*a, **k):
        raise OSError("erisim yok")

    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)
    monkeypatch.setattr(mi.yollar, "ollama_ikili_adaylari", lambda: [ikili])
    monkeypatch.setattr(mi, "_Popen", patla)
    assert mi.sunucuyu_hazirla(bekle_sn=0) is False


# --------------------------------------------------------------------------- indir
class Sahte:
    """`ollama_client.pull` yerine geçer: model başına senaryo (liste) uygular."""

    def __init__(self, senaryo):
        self.senaryo = senaryo           # model -> [adım, ...]; adım: ("ilerle", ind, top) | ("hata", istisna)
        self.cagrilar: list[str] = []

    def __call__(self, model, ilerleme=None, iptal=None, base_url=""):
        self.cagrilar.append(model)
        adimlar = self.senaryo[model]
        adim = adimlar.pop(0) if isinstance(adimlar[0], list) else adimlar
        for a in adim:
            if a[0] == "hata":
                raise a[1]
            ilerleme(a[1], a[2], "pulling x")


def test_ilerleme_modeller_arasinda_birlesir(monkeypatch):
    sahte = Sahte({
        "qwen2.5:7b": [[("ilerle", 0, 0), ("ilerle", int(2.35 * GB), int(4.7 * GB)), ("ilerle", int(4.7 * GB), int(4.7 * GB))]],
        "bge-m3": [[("ilerle", 0, int(1.2 * GB)), ("ilerle", int(0.6 * GB), int(1.2 * GB)),
                    ("ilerle", int(1.2 * GB), int(1.2 * GB))]],
    })
    monkeypatch.setattr(oc, "pull", sahte)
    gelen: list[mi.IndirmeDurumu] = []
    mi.indir(["qwen2.5:7b", "bge-m3"], gelen.append)
    assert sahte.cagrilar == ["qwen2.5:7b", "bge-m3"]
    ilk = gelen[0]
    assert (ilk.model, ilk.sira, ilk.model_sayisi) == ("qwen2.5:7b", 1, 2)
    assert ilk.genel_yuzde == 0 and ilk.toplam_bayt == int(4.7 * GB) + int(1.2 * GB)   # ikinci model yaklaşık boyutla
    yari = gelen[1]
    assert yari.model_yuzde == pytest.approx(50.0)
    assert yari.genel_yuzde == pytest.approx(100 * 2.35 / 5.9, abs=0.01)
    assert "qwen2.5:7b (1/2) · %50" in yari.metin
    ilk_model_bitti = gelen[2]
    assert ilk_model_bitti.model_yuzde == 100.0
    assert ilk_model_bitti.genel_yuzde == pytest.approx(100 * 4.7 / 5.9, abs=0.01)
    ikinci_yari = gelen[4]
    assert (ikinci_yari.model, ikinci_yari.sira) == ("bge-m3", 2)
    assert ikinci_yari.indirilen_bayt == int(4.7 * GB) + int(0.6 * GB)       # biten model + süren model
    assert ikinci_yari.genel_yuzde == pytest.approx(100 * 5.3 / 5.9, abs=0.01)
    assert gelen[-1].genel_yuzde == pytest.approx(100.0)


def test_kalan_sure_kayan_hizdan_ve_metin(monkeypatch):
    t = [0.0]
    monkeypatch.setattr(mi, "_saat", lambda: t[0])

    def pull(model, ilerleme=None, iptal=None, base_url=""):
        toplam = 1_200_000_000
        for sn, bayt in [(0, 0), (1, 10_000_000), (2, 20_000_000), (12, 120_000_000)]:
            t[0] = float(sn)
            ilerleme(bayt, toplam, "pulling x")

    monkeypatch.setattr(oc, "pull", pull)
    gelen: list[mi.IndirmeDurumu] = []
    mi.indir(["bge-m3"], gelen.append)
    son = gelen[-1]
    # hız: (120-10) MB / 11 sn = 10 MB/sn (son ≤15 sn penceresi); kalan 1080 MB → 108 sn → "yaklaşık 2 dk"
    assert son.kalan_sn == pytest.approx(108.0)
    assert son.metin == "bge-m3 (1/1) · %10 · yaklaşık 2 dk kaldı"


def test_yeniden_deneme_sunucu_hazirlanir_ve_sonunda_basarir(monkeypatch):
    sahte = Sahte({"bge-m3": [[("hata", oc.OllamaUnavailableError("kesildi"))],
                              [("hata", oc.OllamaIndirmeHatasi("gecici ag hatasi"))],
                              [("ilerle", 5, 10)]]})
    hazirlanan = []
    monkeypatch.setattr(oc, "pull", sahte)
    monkeypatch.setattr(mi, "sunucuyu_hazirla", lambda *a, **k: hazirlanan.append(1) or True)
    gelen = []
    mi.indir(["bge-m3"], gelen.append, deneme=3)
    assert sahte.cagrilar == ["bge-m3"] * 3
    assert len(hazirlanan) == 2                  # her başarısız denemeden sonra (sonuncu hariç)
    assert gelen                                 # üçüncü denemede ilerleme geldi


class SahteSurec:
    def __init__(self, bitti=None):
        self.bitti, self.kapatildi = bitti, 0

    def poll(self):
        return self.bitti

    def terminate(self):
        self.kapatildi += 1

    def wait(self, timeout=None):
        return 0


def test_yanitsiz_kalan_indirmede_eklenin_sunucusu_yenilenir(monkeypatch):
    """Takılan sunucu sonraki istekleri de yanıtsız bırakıyordu; yalnız yeni sunucuda indirme başladı."""
    surec = SahteSurec()
    monkeypatch.setattr(mi, "_sunucu_sureci", surec)
    monkeypatch.setattr(oc, "pull", Sahte({"bge-m3": [[("hata", oc.OllamaTimeoutError("120 sn yanıtsız"))],
                                                       [("ilerle", 5, 10)]]}))
    acilan = []
    monkeypatch.setattr(mi, "sunucuyu_hazirla", lambda *a, **k: acilan.append(surec.kapatildi) or True)
    mi.indir(["bge-m3"], None)
    assert acilan == [1]                         # önce takılan kapandı, sonra yenisi açıldı


@pytest.mark.parametrize("hata, surec", [
    (oc.OllamaUnavailableError("kesildi"), SahteSurec()),            # zaman aşımı değil: sunucuya dokunulmaz
    (oc.OllamaTimeoutError("yanıtsız"), SahteSurec(bitti=0)),        # süreç zaten bitmiş
    (oc.OllamaTimeoutError("yanıtsız"), None),                       # sunucuyu EKLE başlatmadı
])
def test_baska_durumda_sunucu_kapatilmaz(monkeypatch, hata, surec):
    monkeypatch.setattr(mi, "_sunucu_sureci", surec)
    monkeypatch.setattr(oc, "pull", Sahte({"bge-m3": [[("hata", hata)], [("ilerle", 5, 10)]]}))
    monkeypatch.setattr(mi, "sunucuyu_hazirla", lambda *a, **k: True)
    mi.indir(["bge-m3"], None)
    assert surec is None or surec.kapatildi == 0


def test_yeniden_deneme_tukenince_turkce_hata(monkeypatch):
    sahte = Sahte({"bge-m3": [[("hata", oc.OllamaUnavailableError("kesildi"))]] * 3})
    monkeypatch.setattr(oc, "pull", sahte)
    monkeypatch.setattr(mi, "sunucuyu_hazirla", lambda *a, **k: True)
    with pytest.raises(mi.IndirmeHatasi) as e:
        mi.indir(["bge-m3"], None, deneme=3)
    assert "bge-m3" in str(e.value) and "indirilemedi" in str(e.value)
    assert sahte.cagrilar == ["bge-m3"] * 3


def test_kalici_hata_yeniden_denenmez(monkeypatch):
    sahte = Sahte({"bge-m3": [[("hata", oc.OllamaIndirmeHatasi("bge-m3 indirilemedi: diskte yeterli boş yer yok.", True))]]})
    monkeypatch.setattr(oc, "pull", sahte)
    with pytest.raises(mi.IndirmeHatasi) as e:
        mi.indir(["bge-m3"], None, deneme=3)
    assert "boş yer" in str(e.value)
    assert sahte.cagrilar == ["bge-m3"]


def test_iptal_yeniden_denenmeden_yukari_cikar(monkeypatch):
    iptal = threading.Event()

    def pull(model, ilerleme=None, iptal=None, base_url=""):
        raise oc.OllamaIndirmeIptal("iptal")

    monkeypatch.setattr(oc, "pull", pull)
    with pytest.raises(mi.IndirmeIptal):
        mi.indir(["bge-m3", "qwen2.5:7b"], None, iptal)


def test_iptal_set_ise_hic_baslamaz(monkeypatch):
    cagrildi = []
    monkeypatch.setattr(oc, "pull", lambda *a, **k: cagrildi.append(1))
    iptal = threading.Event()
    iptal.set()
    with pytest.raises(mi.IndirmeIptal):
        mi.indir(["bge-m3"], None, iptal)
    assert cagrildi == []
