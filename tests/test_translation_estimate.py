"""Bilgisayara göre tahmini çeviri süresi (src/sysinfo.py) testleri. Ollama ve gerçek donanım sorgusu gerekmez."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest

from src import sysinfo
from src.ai_local import ollama_client as oc
from src.sysinfo import HardwareInfo

MODEL = oc.TRANSLATION_MODEL
ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"

REF = HardwareInfo(cpu_name="13th Gen Intel(R) Core(TM) i7-1355U", cores=10, threads=12, ram_gb=16.0)


@pytest.fixture()
def perf(tmp_path, monkeypatch):
    p = tmp_path / "perf.json"
    monkeypatch.setenv("EKLE_PERF_FILE", str(p))
    return p


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """B2: panel ayarları okunurken Qt, Windows'ta gerçek kayıt defteri anahtarını oluşturur/yazar.
    Testler gerçek depoya dokunmasın diye panelin ``QSettings``i geçici INI dosyasına yönlendirilir."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture(autouse=True)
def _sabit_aktif_ceviri_modeli(monkeypatch):
    """D7i-3: model verilmezse süre tahmini artık donanıma göre SEÇİLEN çeviri modelini kullanıyor.
    Testler makineden bağımsız kalsın diye seçim ``TRANSLATION_MODEL``'e sabitlenir (gerçek donanım/Ollama sorgusu yok)."""
    monkeypatch.setattr(oc, "active_translation_model", lambda: MODEL)


# ------------------------------------------------------------------ donanım sınıfı varsayımları
def test_reference_machine_buyuk_model_2_5_tokens_per_sec():
    # D7j: model verilmezse büyük model (14B) varsayımı -> referans işlemcide 2,5 token/sn
    assert sysinfo.default_tokens_per_sec(REF) == pytest.approx(2.5)
    assert sysinfo.REF_CPU_TPS_BUYUK == pytest.approx(2.5)
    assert sysinfo.REF_CPU_TPS_KUCUK == pytest.approx(4.9)
    assert sysinfo.REF_CPU_TOKENS_PER_SEC == pytest.approx(sysinfo.REF_CPU_TPS_BUYUK)   # geriye uyum (eski ad)


@pytest.mark.parametrize("info,expected", [
    (HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="RTX 4090", gpu_vram_gb=24), 25.0),
    (HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="RTX 3080", gpu_vram_gb=12), 25.0),
    (HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="RTX 3060", gpu_vram_gb=8), 8.0),
    (HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="GTX 1660", gpu_vram_gb=6), 8.0),
    (HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="RTX 3050", gpu_vram_gb=4), 2.5),   # küçük kart: işlemci
    (HardwareInfo(cores=20, threads=28, ram_gb=64), 5.0),                                       # çekirdekle ölçekle
    (HardwareInfo(cores=4, threads=8, ram_gb=16), 1.0),
    (HardwareInfo(cores=10, threads=12, ram_gb=8), 1.25),                                       # az RAM: yarı hız
    (HardwareInfo(cores=0, threads=0, ram_gb=0), 2.5),                                          # bilinmiyor: referans
])
def test_default_speed_by_hardware_class(info, expected):
    assert sysinfo.default_tokens_per_sec(info) == pytest.approx(expected)


def test_cpu_scale_is_clamped():
    assert sysinfo.default_tokens_per_sec(HardwareInfo(cores=1, threads=2, ram_gb=16)) == pytest.approx(0.75)
    assert sysinfo.default_tokens_per_sec(HardwareInfo(cores=128, threads=256, ram_gb=512)) == pytest.approx(7.5)


def test_seconds_per_page_formula():
    # Girdi süresi ölçülmemişse donanım sınıfı varsayımı: CPU 30 sn/sayfa, GPU 5 sn/sayfa.
    assert sysinfo.seconds_per_page(3.0) == pytest.approx(550 / 3.0 + 30.0)
    assert sysinfo.seconds_per_page(3.0, gpu=True) == pytest.approx(550 / 3.0 + 5.0)
    assert sysinfo.seconds_per_page(25.0, gpu=True) == pytest.approx(22.0 + 5.0)
    # Girdi hızı ölçüldüyse: INPUT_TOKENS_PER_PAGE / prompt_tps (donanım sınıfı yok sayılır).
    assert sysinfo.seconds_per_page(3.0, prompt_tps=25.0) == pytest.approx(550 / 3.0 + 900 / 25.0)
    assert sysinfo.seconds_per_page(3.0, prompt_tps=25.0, gpu=True) == pytest.approx(550 / 3.0 + 900 / 25.0)
    assert sysinfo.seconds_per_page(0) > 1000   # sıfıra bölme yok


def test_input_sec_per_page_defaults_and_measurement():
    assert sysinfo.input_sec_per_page() == pytest.approx(sysinfo.INPUT_SEC_PER_PAGE_CPU)
    assert sysinfo.input_sec_per_page(gpu=True) == pytest.approx(sysinfo.INPUT_SEC_PER_PAGE_GPU)
    assert sysinfo.INPUT_SEC_PER_PAGE_CPU == pytest.approx(30.0)
    assert sysinfo.INPUT_SEC_PER_PAGE_GPU == pytest.approx(5.0)
    assert sysinfo.INPUT_SEC_PER_PAGE == pytest.approx(5.0)      # geriye uyum (ölçüm betiği okur)
    assert sysinfo.INPUT_TOKENS_PER_PAGE == 900
    assert sysinfo.input_sec_per_page(prompt_tps=45.0) == pytest.approx(20.0)
    assert sysinfo.input_sec_per_page(prompt_tps=0.0, gpu=True) == pytest.approx(5.0)   # geçersiz ölçüm -> varsayım


@pytest.mark.parametrize("info,pages,minutes", [
    (REF, 6, math.ceil(6 * (550 / 2.5 + 30) / 60)),                                               # 25 dk (CPU girdi payı 30 sn)
    (HardwareInfo(cores=10, threads=12, ram_gb=32, gpu_name="RTX 4090", gpu_vram_gb=24), 6, 3),   # 6*27 s = 2,7 dk
    (HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="RTX 3060", gpu_vram_gb=8), 6,
     math.ceil(6 * (550 / 8 + 5) / 60)),
])
def test_estimate_without_measurement_per_profile(perf, info, pages, minutes):
    est = sysinfo.estimate_translation(pages, info=info)
    assert est.measured is False
    assert est.minutes == minutes


def test_gpu_profile_is_faster_than_office_pc(perf):
    gpu = HardwareInfo(cores=10, threads=12, ram_gb=32, gpu_name="RTX 4090", gpu_vram_gb=24)
    assert sysinfo.estimate_translation(10, info=gpu).minutes < sysinfo.estimate_translation(10, info=REF).minutes


def test_zero_pages_zero_minutes(perf):
    assert sysinfo.estimate_translation(0, info=REF).minutes == 0


# ------------------------------------------------------------------ D7j: varsayım modelin boyutuna göre
def test_kucuk_modelde_islemci_varsayimi_hizli():
    assert sysinfo.default_tokens_per_sec(REF, "qwen2.5:7b") == pytest.approx(sysinfo.REF_CPU_TPS_KUCUK)
    assert sysinfo.default_tokens_per_sec(REF, "qwen2.5:14b") == pytest.approx(sysinfo.REF_CPU_TPS_BUYUK)
    # tanınmayan/verilmeyen model -> büyük (14B) varsayımı
    assert sysinfo.default_tokens_per_sec(REF, "baska:model") == pytest.approx(sysinfo.REF_CPU_TPS_BUYUK)
    assert sysinfo.default_tokens_per_sec(REF) == pytest.approx(sysinfo.REF_CPU_TPS_BUYUK)
    # büyük/küçük harf ve boşluk duyarsız
    assert sysinfo.default_tokens_per_sec(REF, "  QWEN2.5:7B ") == pytest.approx(sysinfo.REF_CPU_TPS_KUCUK)


def test_kucuk_modelde_cekirdek_ve_ram_kurallari_ayni():
    # Ölçekleme ve az RAM kuralı modelden bağımsız: 7B referans hızı 4,9 üzerinden.
    assert sysinfo.default_tokens_per_sec(HardwareInfo(cores=20, threads=28, ram_gb=64),
                                          "qwen2.5:7b") == pytest.approx(9.8)
    assert sysinfo.default_tokens_per_sec(HardwareInfo(cores=10, threads=12, ram_gb=8),
                                          "qwen2.5:7b") == pytest.approx(2.45)


def test_ekran_karti_varsayimi_modelden_bagimsiz():
    gpu = HardwareInfo(cores=10, threads=12, ram_gb=32, gpu_name="RTX 4090", gpu_vram_gb=24)
    kucuk_kart = HardwareInfo(cores=10, threads=12, ram_gb=16, gpu_name="RTX 3060", gpu_vram_gb=8)
    assert sysinfo.default_tokens_per_sec(gpu, "qwen2.5:7b") == pytest.approx(25.0)
    assert sysinfo.default_tokens_per_sec(gpu, "qwen2.5:14b") == pytest.approx(25.0)
    assert sysinfo.default_tokens_per_sec(kucuk_kart, "qwen2.5:7b") == pytest.approx(8.0)


def test_tahmin_olcumsuz_kucuk_modelde_7b_referansina_yakin(perf, monkeypatch):
    """D7j: referans ölçüm (7B, 3 sayfa ≈ 440 sn). Ölçümsüz İLK tahmin 0,8–1,25 oranında kalmalı."""
    monkeypatch.setattr(oc, "active_translation_model", lambda: "qwen2.5:7b")
    est = sysinfo.estimate_translation(3, info=REF)
    assert est.measured is False
    assert est.tokens_per_sec == pytest.approx(sysinfo.REF_CPU_TPS_KUCUK)
    tahmin_sn = 3 * est.seconds_per_page
    assert 440 * 0.8 <= tahmin_sn <= 440 * 1.25


def test_tahmin_varsayimi_aktif_modelin_boyutunu_kullanir(perf, monkeypatch):
    """Ölçüm yokken donanım varsayımı da seçilmiş modelin boyutuna göre yapılır."""
    monkeypatch.setattr(oc, "active_translation_model", lambda: "qwen2.5:7b")
    kucuk = sysinfo.estimate_translation(3, info=REF)
    monkeypatch.setattr(oc, "active_translation_model", lambda: "qwen2.5:14b")
    buyuk = sysinfo.estimate_translation(3, info=REF)
    assert kucuk.tokens_per_sec > buyuk.tokens_per_sec
    assert kucuk.minutes < buyuk.minutes
    assert buyuk.tokens_per_sec == pytest.approx(sysinfo.REF_CPU_TPS_BUYUK)
    # açıkça model verilerek de aynı sonuç (seçim sorgulanmaz)
    assert sysinfo.estimate_translation(3, model="qwen2.5:7b", info=REF).tokens_per_sec == pytest.approx(
        sysinfo.REF_CPU_TPS_KUCUK)


# ------------------------------------------------------------------ ölçüm kaydı (perf.json)
def test_record_and_read_back(perf):
    assert sysinfo.measured_tokens_per_sec(MODEL) is None
    sysinfo.record_speed(MODEL, 100, 20e9)            # 5 token/sn
    assert perf.exists()
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(5.0)
    sysinfo.record_speed(MODEL, 300, 30e9)            # 10 token/sn -> ortalama 7,5
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(7.5)
    data = json.loads(perf.read_text(encoding="utf-8"))
    assert data["models"][MODEL]["samples"] == 2
    assert sysinfo.measured_tokens_per_sec("baska:model") is None   # model başına ayrı kayıt


def test_running_average_becomes_exponential(perf):
    for _ in range(30):
        sysinfo.record_speed(MODEL, 100, 10e9)        # 10 token/sn
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(10.0)
    sysinfo.record_speed(MODEL, 200, 10e9)            # 20 token/sn: tek örnek ortalamayı az oynatır
    v = sysinfo.measured_tokens_per_sec(MODEL)
    assert 10.5 < v < 12.5


@pytest.mark.parametrize("count,dur", [(5, 1e9), (0, 1e9), (None, 1e9), (100, 0), (100, None), (100, -5)])
def test_invalid_or_tiny_samples_are_ignored(perf, count, dur):
    sysinfo.record_speed(MODEL, count, dur)
    assert sysinfo.measured_tokens_per_sec(MODEL) is None
    assert not perf.exists()


def test_corrupt_perf_file_is_harmless(perf):
    perf.write_text("{bozuk json", encoding="utf-8")
    assert sysinfo.measured_tokens_per_sec(MODEL) is None
    sysinfo.record_speed(MODEL, 100, 10e9)            # bozuk dosyanın üstüne yazar
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(10.0)


def test_unwritable_perf_path_does_not_raise(tmp_path, monkeypatch):
    blocker = tmp_path / "dosya"
    blocker.write_text("x")
    monkeypatch.setenv("EKLE_PERF_FILE", str(blocker / "alt" / "perf.json"))   # üst öğe dosya
    sysinfo.record_speed(MODEL, 100, 10e9)             # sessizce yutulur
    assert sysinfo.measured_tokens_per_sec(MODEL) is None


def test_estimate_prefers_measurement_over_hardware(perf):
    before = sysinfo.estimate_translation(6, info=REF)
    sysinfo.record_speed(MODEL, 250, 10e9)            # 25 token/sn ölçüldü (ekran kartlı gibi)
    after = sysinfo.estimate_translation(6, info=REF)
    assert before.measured is False and after.measured is True
    assert after.tokens_per_sec == pytest.approx(25.0)
    # girdi hızı ölçülmediği için işlemci varsayımı (30 sn/sayfa) geçerli: 6 * (22 + 30) = 312 sn -> 6 dk
    assert after.measured is True and after.prompt_tokens_per_sec is None and after.gpu is False
    assert after.minutes == 6 and after.minutes < before.minutes


# ------------------------------------------------------------------ D7i-3: model verilmezse AKTİF çeviri modeli
def test_tahmin_aktif_ceviri_modelinin_olcumunu_kullanir(perf, monkeypatch):
    """Model verilmediğinde tahmin, donanıma göre seçilmiş çeviri modelinin ölçümünü kullanır (sabit 14B değil)."""
    kucuk = "qwen2.5:7b"
    monkeypatch.setattr(oc, "active_translation_model", lambda: kucuk)
    sysinfo.record_speed(MODEL, 250, 10e9)          # sabit model: 25 token/sn (seçili DEĞİL)
    sysinfo.record_speed(kucuk, 100, 5e9)           # seçili model: 20 token/sn
    assert sysinfo.measured_tokens_per_sec() == pytest.approx(20.0)
    est = sysinfo.estimate_translation(3, info=REF)
    assert est.measured is True
    assert est.tokens_per_sec == pytest.approx(20.0)
    assert est.minutes == math.ceil(3 * sysinfo.seconds_per_page(20.0, None, gpu=False) / 60)


def test_aktif_model_secilmezse_sabit_ceviri_modeline_duser(perf, monkeypatch):
    """Seçim hata verirse tahmin sabit ``TRANSLATION_MODEL`` ölçümüne düşer, istisna üretmez."""
    def _patlat():
        raise RuntimeError("donanım sorgusu başarısız")

    monkeypatch.setattr(oc, "active_translation_model", _patlat)
    sysinfo.record_speed(MODEL, 250, 10e9)          # 25 token/sn
    assert sysinfo.measured_tokens_per_sec() == pytest.approx(25.0)
    assert sysinfo.estimate_translation(3, info=REF).tokens_per_sec == pytest.approx(25.0)


def test_model_verilirse_aktif_secim_sorgulanmaz(perf, monkeypatch):
    """Açıkça model verilen çağrılar seçim yolunu hiç çalıştırmaz (ölçüm betiği/model bazlı testler için)."""
    cagrilar: list[int] = []

    def _say() -> str:
        cagrilar.append(1)
        return MODEL

    monkeypatch.setattr(oc, "active_translation_model", _say)
    sysinfo.record_speed("baska:model", 200, 10e9)
    assert sysinfo.measured_tokens_per_sec("baska:model") == pytest.approx(20.0)
    assert sysinfo.estimate_translation(3, model="baska:model", info=REF).tokens_per_sec == pytest.approx(20.0)
    assert cagrilar == []


def test_ollama_generate_records_speed(perf, monkeypatch):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {"response": "merhaba", "eval_count": 120, "eval_duration": 8_000_000_000})
    assert oc.generate("x", model=MODEL) == "merhaba"
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(15.0)


def test_ollama_generate_without_stats_leaves_no_file(perf, monkeypatch):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {"response": "merhaba"})
    assert oc.generate("x", model=MODEL) == "merhaba"
    assert not perf.exists()


def test_ollama_generate_girdi_hizini_da_kaydeder(perf, monkeypatch):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {
        "response": "merhaba", "eval_count": 120, "eval_duration": 8_000_000_000,
        "prompt_eval_count": 900, "prompt_eval_duration": 20_000_000_000})
    assert oc.generate("x", model=MODEL) == "merhaba"
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(15.0)
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) == pytest.approx(45.0)


# ------------------------------------------------------------------ girdi (istem) hızı ölçümü
def test_prompt_speed_recorded_and_read_back(perf):
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) is None
    sysinfo.record_prompt_speed(MODEL, 900, 20e9)          # 45 token/sn girdi
    assert perf.exists()
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) == pytest.approx(45.0)
    assert sysinfo.measured_tokens_per_sec(MODEL) is None   # iki ölçüm birbirine karışmaz
    sysinfo.record_prompt_speed(MODEL, 1800, 20e9)          # 90 token/sn -> ort. 67,5
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) == pytest.approx(67.5)


def test_girdi_ve_cikti_hizi_ayni_kayitta_yasar(perf):
    sysinfo.record_speed(MODEL, 100, 20e9)                  # 5 token/sn çıktı
    sysinfo.record_prompt_speed(MODEL, 900, 20e9)           # 45 token/sn girdi
    sysinfo.record_speed(MODEL, 200, 20e9)                  # 10 -> çıktı ort. 7,5
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(7.5)
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) == pytest.approx(45.0)   # silinmedi
    data = json.loads(perf.read_text(encoding="utf-8"))
    assert data["models"][MODEL]["samples"] == 2 and data["models"][MODEL]["prompt_samples"] == 1


def test_eski_perf_json_girdi_alani_olmadan_calisir(perf):
    """Girdi ölçümü alanı olmayan eski perf.json dosyası bozulmadan okunur."""
    perf.write_text(json.dumps({"models": {MODEL: {"tps": 5.0, "samples": 3}}}), encoding="utf-8")
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(5.0)
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) is None
    est = sysinfo.estimate_translation(3, info=REF)
    assert est.prompt_tokens_per_sec is None and est.gpu is False
    assert est.minutes == math.ceil(3 * (550 / 5 + 30) / 60)
    # eski kayda girdi ölçümü eklenince çıktı hızı silinmez
    sysinfo.record_prompt_speed(MODEL, 450, 10e9)
    assert sysinfo.measured_tokens_per_sec(MODEL) == pytest.approx(5.0)
    assert sysinfo.measured_prompt_tokens_per_sec(MODEL) == pytest.approx(45.0)


def test_girdi_hizi_olcumu_tahmine_girer(perf):
    sysinfo.record_speed(MODEL, 492, 100e9)                 # 4,92 token/sn çıktı
    before = sysinfo.estimate_translation(3, info=REF)
    sysinfo.record_prompt_speed(MODEL, 6000, 100e9)         # 60 token/sn girdi (900 token -> 15 sn/sayfa)
    after = sysinfo.estimate_translation(3, info=REF)
    assert before.prompt_tokens_per_sec is None and after.prompt_tokens_per_sec == pytest.approx(60.0)
    assert after.seconds_per_page == pytest.approx(550 / 4.92 + 900 / 60)
    assert after.seconds_per_page < before.seconds_per_page   # ölçüm, CPU varsayımını (30 sn) düşürdü


def test_referans_olcum_tahmini_440_sn_icinde_kalir(perf):
    """Referans ölçüm (TEST_DURUMU 14.1): 3 sayfa ≈ 440 sn, üretim 4,92 token/sn.
    Girdi payı ≈ (440 - 3*550/4,92)/3 ≈ 35 sn/sayfa -> ölçülen girdi hızı ≈ 900/35 ≈ 25,7 token/sn."""
    sysinfo.record_speed(MODEL, 492, 100e9)
    sysinfo.record_prompt_speed(MODEL, 257, 10e9)
    tahmin_sn = 3 * sysinfo.estimate_translation(3, info=REF).seconds_per_page
    assert 440 * 0.85 <= tahmin_sn <= 440 * 1.15


def test_perf_file_location(monkeypatch):
    monkeypatch.delenv("EKLE_PERF_FILE", raising=False)
    from src import logging_setup

    monkeypatch.setattr("src.plat._ZORLA", "windows")     # Mac yolu test_plat_yollar'da
    assert sysinfo.perf_file() == logging_setup.LOG_DIR / "perf.json"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert sysinfo.perf_file() == logging_setup.LOG_DIR.parent / "perf.json"


# ------------------------------------------------------------------ yedek yollar
def test_run_returns_none_for_missing_program():
    assert sysinfo._run(["ekle-olmayan-program-xyz"]) is None


def test_no_nvidia_smi_means_no_gpu(monkeypatch):
    monkeypatch.setattr(sysinfo.shutil, "which", lambda name: None)
    monkeypatch.setattr(sysinfo.Path, "exists", lambda self: False)
    assert sysinfo._nvidia_gpu() == ("", 0.0)


def test_nvidia_smi_failure_means_no_gpu(monkeypatch):
    monkeypatch.setattr(sysinfo, "_nvidia_smi_path", lambda: "nvidia-smi")
    monkeypatch.setattr(sysinfo, "_run", lambda *a, **k: None)
    assert sysinfo._nvidia_gpu() == ("", 0.0)


def test_nvidia_smi_picks_largest_gpu(monkeypatch):
    monkeypatch.setattr(sysinfo, "_nvidia_smi_path", lambda: "nvidia-smi")
    monkeypatch.setattr(sysinfo, "_run",
                        lambda *a, **k: "NVIDIA GeForce RTX 3050 Laptop GPU, 4096\nNVIDIA RTX A4000, 16376\nbozuk satır\n")
    name, gb = sysinfo._nvidia_gpu()
    assert name == "NVIDIA RTX A4000" and gb == pytest.approx(16.0, abs=0.1)


def test_powershell_cim_cpu_query(monkeypatch):
    out = json.dumps({"Name": "13th Gen Intel(R) Core(TM) i7-1355U", "NumberOfCores": 10,
                      "NumberOfLogicalProcessors": 12})
    monkeypatch.setattr(sysinfo, "_run", lambda args, **k: out if args[0] == "powershell" else None)
    assert sysinfo._query_cpu_windows() == {"name": "13th Gen Intel(R) Core(TM) i7-1355U", "cores": 10, "threads": 12}


def test_wmic_fallback_when_powershell_fails(monkeypatch):
    wmic = "Name=Intel(R) Core(TM) i5\nNumberOfCores=4\nNumberOfLogicalProcessors=8\n"
    monkeypatch.setattr(sysinfo, "_run", lambda args, **k: wmic if args[0] == "wmic" else None)
    assert sysinfo._query_cpu_windows() == {"name": "Intel(R) Core(TM) i5", "cores": 4, "threads": 8}


def test_all_queries_fail_still_returns_hardware(monkeypatch):
    """wmic de PowerShell de hata verir, nvidia-smi yok: istisna yok, iş parçacığı sayısından tahmin."""
    monkeypatch.setattr(sysinfo, "_run", lambda *a, **k: None)
    monkeypatch.setattr(sysinfo, "_nvidia_smi_path", lambda: None)
    monkeypatch.setattr(sysinfo, "_registry_cpu_name", lambda: "")
    monkeypatch.setattr(sysinfo.platform, "processor", lambda: "Bilinmeyen İşlemci")
    monkeypatch.setattr(sysinfo.os, "cpu_count", lambda: 8)
    info = sysinfo.detect_hardware()
    assert info.cpu_name == "Bilinmeyen İşlemci" or info.cpu_name   # kayıt defteri yoksa platform adı
    assert info.threads == 8 and info.cores == 4
    assert not info.has_gpu
    assert sysinfo.default_tokens_per_sec(info) > 0


def test_hardware_profile_is_cached_and_survives_detection_error(monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("sorgu patladı")

    monkeypatch.setattr(sysinfo, "detect_hardware", boom)
    monkeypatch.setattr(sysinfo, "_hw_cache", None)
    a = sysinfo.hardware_profile()
    b = sysinfo.hardware_profile()
    assert a is b and len(calls) == 1      # hata sonrası da önbelleğe alınır, bir daha sorgulanmaz
    monkeypatch.setattr(sysinfo, "detect_hardware", lambda: REF)
    assert sysinfo.hardware_profile(refresh=True) is REF


def test_real_hardware_detection_runs():
    info = sysinfo.detect_hardware()
    assert info.threads >= 1 and info.cores >= 1 and info.ram_gb >= 0


def test_format_minutes():
    assert sysinfo.format_minutes(0) == "1 dk"
    assert sysinfo.format_minutes(4) == "4 dk"
    assert sysinfo.format_minutes(60) == "1 sa"
    assert sysinfo.format_minutes(75) == "1 sa 15 dk"


# ------------------------------------------------------------------ arayüz metni
def test_export_panel_info_texts(monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from src.ui.widgets.common import InfoIcon
    from src.ui.widgets.export_panel import ExportPanel

    monkeypatch.setattr(sysinfo, "memory_pressure_warning", lambda *a, **k: "")   # makineden bağımsız metin
    app = QApplication.instance() or QApplication([])   # noqa: F841 — başvuru tutulmazsa çöker
    p = ExportPanel()
    p.set_translation_info(3, 6, 19, 3, 0, measured=True)
    t = p.translate_info.text()
    assert t == "3 yabancı belge (6 sayfa) çevrilecek · bu bilgisayarda tahmini ~19 dk"
    p.set_translation_info(3, 6, 19, 3, 0, measured=False)
    assert p.translate_info.text().endswith("~19 dk (yaklaşık)")
    p.set_translation_info(3, 6, 31, 3, 0, measured=True)
    assert "uzun sürebilir; gerekmeyen belgelerin çevirisini kapatabilirsiniz" in p.translate_info.text()
    p.set_translation_info(3, 6, 30, 3, 0, measured=True)
    assert "uzun sürebilir" not in p.translate_info.text()
    p.set_translation_info(2, 4, 95, 3, 1, measured=True)
    assert "~1 sa 35 dk" in p.translate_info.text() and "1 belge çevrilmeden eklenecek" in p.translate_info.text()
    tips = " ".join(i.toolTip() for i in p.findChildren(InfoIcon))
    assert "Tahmin, bu bilgisayarda ölçülen çeviri hızına göre yapılır; ilk çeviriden sonra daha isabetli olur." in tips
    for t in (p.translate_info.text(), tips):
        assert "ollama" not in t.lower() and "qwen" not in t.lower()


# ------------------------------------------------------------------ denetleyici bütünleşmesi
@pytest.fixture(scope="module")
def workspace():
    if not PETITION.exists() or not CLIENT_DIR.exists():
        subprocess.run([sys.executable, "setup_test_env.py"], cwd=ROOT, check=True)
    return PETITION, CLIENT_DIR


def test_controller_uses_measured_speed_and_window_text(workspace, tmp_path, perf, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from src.ui import controller as controller_mod
    from src.ui.controller import EkleController
    from src.ui.main_window import MainWindow

    assert not hasattr(controller_mod, "TRANSLATE_SEC_PER_PAGE")   # sabit 40 sn/sayfa kaldırıldı
    monkeypatch.setattr(sysinfo, "hardware_profile", lambda refresh=False: REF)
    app = QApplication.instance() or QApplication([])
    petition, client = workspace
    ctl = EkleController(use_llm=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = petition, client, tmp_path / "cikti"
    win = MainWindow(ctl, answer=lambda k, c: True, poll_ollama=False, show_summary=False)
    win.run_analysis_sync()
    app.processEvents()
    ctl.set_translate_all(True)
    n, pages, minutes, measured = ctl.translation_estimate_ex()
    assert n > 0 and pages > 0 and measured is False
    assert minutes == math.ceil(pages * sysinfo.seconds_per_page(sysinfo.default_tokens_per_sec(REF, MODEL)) / 60)
    win._update_kpis()
    assert "bu bilgisayarda tahmini" in win.export_panel.translate_info.text()
    assert "(yaklaşık)" in win.export_panel.translate_info.text()
    # ölçüm gelince: hızlı makine -> daha kısa süre, "(yaklaşık)" kalkar
    sysinfo.record_speed(MODEL, 250, 10e9)
    n2, pages2, minutes2, measured2 = ctl.translation_estimate_ex()
    assert (n2, pages2) == (n, pages) and measured2 is True and minutes2 < minutes
    win._update_kpis()
    assert "(yaklaşık)" not in win.export_panel.translate_info.text()
    assert f"~{sysinfo.format_minutes(minutes2)}" in win.export_panel.translate_info.text()
    # hepsi kapalı -> süre yok
    ctl.set_translate_all(False)
    assert ctl.translation_estimate_ex()[:3] == (0, 0, 0)
    win.close()


# ------------------------------------------------------------------ düşük bellek uyarısı (D7f)
def test_bellek_uyarisi_az_bos_bellekte_metin_dondurur(monkeypatch):
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: 8.0)          # 14B (9,9 GB) için yetmez
    uyari = sysinfo.memory_pressure_warning()
    assert uyari == ("Bu bilgisayarda boş bellek az; çeviri çok yavaş olabilir veya yarıda kalabilir. "
                     "Açık programları kapatıp yeniden deneyin.")
    assert "qwen" not in uyari.lower() and "ollama" not in uyari.lower()   # teknik terim/model adı yok
    assert sysinfo.memory_pressure_warning(sysinfo.MODEL_GB_KUCUK) == ""    # 7B için 8 GB yeterli


def test_bellek_uyarisi_yeterli_bellekte_bos(monkeypatch):
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: 32.0)
    assert sysinfo.memory_pressure_warning() == ""
    assert sysinfo.memory_pressure_warning(sysinfo.MODEL_GB_KUCUK) == ""


def test_bellek_uyarisi_siniri_model_arti_iki_gb(monkeypatch):
    model = sysinfo.MODEL_GB_BUYUK
    esik = model + sysinfo.MODEL_RAM_PAYI_GB                                  # 14B için 11,9 GB
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: esik)
    assert sysinfo.memory_pressure_warning(model) == ""                      # tam sınırda uyarı yok
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: esik - 0.1)
    assert sysinfo.memory_pressure_warning(model) == sysinfo.DUSUK_BELLEK_UYARISI


def test_bellek_uyarisi_okunamayan_bellekte_bos(monkeypatch):
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: 0.0)               # sorgu başarısız -> bilinmiyor
    assert sysinfo.memory_pressure_warning() == ""


def test_export_panel_bellek_uyarisini_tahmin_metnine_ekler(monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841 — başvuru tutulmazsa çöker
    p = ExportPanel()
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: 4.0)
    p.set_translation_info(2, 4, 14, 2, 0, measured=True)                    # uyarı kendiliğinden eklenir
    t = p.translate_info.text()
    assert t.endswith(sysinfo.DUSUK_BELLEK_UYARISI) and "tahmini ~14 dk" in t
    p.set_translation_info(2, 4, 14, 2, 0, measured=True, memory_warning="")  # çağıran boş verdi -> eklenmez
    assert p.translate_info.text() == "2 yabancı belge (4 sayfa) çevrilecek · bu bilgisayarda tahmini ~14 dk"
    p.set_translation_info(0, 0, 0, 0, 0, measured=True)                     # yabancı belge yok -> uyarı yok
    assert p.translate_info.text() == "Yabancı dilde belge yok."


def test_bellek_esigi_aktif_ceviri_modeline_gore(monkeypatch):
    # D7k/D7f düzeltmesi: eşik artık AKTİF çeviri modelinin boyutuna göre (7B 5,5 GB, 14B 9,9 GB)
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: 8.0)
    monkeypatch.setattr(oc, "active_translation_model", lambda: "qwen2.5:7b")
    assert sysinfo.memory_pressure_warning() == ""                            # 5,5 + 2 = 7,5 GB -> 8 GB yeter
    monkeypatch.setattr(oc, "active_translation_model", lambda: "qwen2.5:14b")
    assert sysinfo.memory_pressure_warning() == sysinfo.DUSUK_BELLEK_UYARISI  # 9,9 + 2 = 11,9 GB -> yetmez
    # açıkça verilen boyut her zaman öncelikli
    assert sysinfo.memory_pressure_warning(sysinfo.MODEL_GB_KUCUK) == ""
    assert sysinfo.memory_pressure_warning(sysinfo.MODEL_GB_BUYUK) == sysinfo.DUSUK_BELLEK_UYARISI


def test_bellek_esigi_model_secilemezse_buyuk_varsayimi(monkeypatch):
    # seçim hata verirse yanlış yere susmamak için büyük model varsayımı kullanılır
    def _patla():
        raise RuntimeError("seçim yapılamadı")

    monkeypatch.setattr(oc, "active_translation_model", _patla)
    monkeypatch.setattr(sysinfo, "_avail_ram_gb", lambda: 8.0)
    assert sysinfo.memory_pressure_warning() == sysinfo.DUSUK_BELLEK_UYARISI
