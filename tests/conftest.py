"""Kabul testleri (tests/test_acceptance.py) için uçtan uca fixture'lar.

Akış test_workspace/ üzerinde bir kez (session) çalışır. Veri yoksa setup_test_env.py ile üretilir.
EKLE_ACCEPTANCE_NO_LLM=1 ile Ollama'sız (sezgisel) mod zorlanabilir.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Canlı test atlama kararı yalnız koşunun BAŞINDA verilen ayara bakar: bazı test modülleri ve araçlar yüklenirken
# ortama EKLE_SKIP_OLLAMA yazar, bu da canlı testleri sessizce bütün oturum için kapatıyordu (24.12.2026).
_ATLAMA_ISTENDI = os.environ.get("EKLE_SKIP_OLLAMA") == "1"


def pytest_addoption(parser):
    parser.addoption("--canli", action="store_true", default=False,
                     help="Gerçek yerel modelle canlı çeviri testlerini de koş (uzun sürer)")
    parser.addoption("--model", default=None,
                     help="Canlı testlerde kullanılacak çeviri modeli (ör. qwen2.5:7b); EKLE_CEVIRI_MODEL'e yazılır")


def pytest_configure(config):
    # KUSUR-33: offscreen Qt + QT_QPA_FONTDIR çok sayıda font dosyasını açık tutar; Windows CRT'nin
    # 512'lik varsayılan sınırı test sırasına bağlı "Too many open files" hatası verir.
    try:
        import ctypes
        # Python 3.12 ve PyMuPDF ucrtbase.dll kullanır; eski msvcrt.dll ayrı bir CRT'dir (KUSUR-35).
        ctypes.cdll.LoadLibrary("ucrtbase.dll")._setmaxstdio(2048)
    except Exception:   # noqa: BLE001 — Windows dışı/yetersiz ortamda sessizce geç
        pass
    # MCP onay kayıtları kullanıcı profiline yazılır; testler gerçek profile dokunmasın (alt süreçler de miras alır).
    import tempfile
    os.environ.setdefault("EKLE_MCP_ONAY_KLASORU", tempfile.mkdtemp(prefix="ekle_mcp_onay_"))
    # 04.11.2026: yerel çeviri varsayılan KAPALI (src/features.py). Çeviri MOTORU testleri kapsam kaybetmesin diye
    # test oturumunda bayrak AÇIK başlar; kapalı varsayılan tests/test_ceviri_askiya.py'de ayrıca doğrulanır.
    os.environ.setdefault("EKLE_YEREL_CEVIRI", "1")
    # Tek model kuralı (düşük VRAM'de istek öncesi öbür modeli boşaltma) testlerde KAPALI başlar: ortamdaki ekran kartına
    # bağlı davranış sahte HTTP testlerini bozmasın. Kural tests/test_ollama_tek_model.py'de açıkça açılıp sınanır.
    os.environ.setdefault("EKLE_TEK_MODEL", "0")
    config.addinivalue_line("markers", "canli_ceviri: gerçek yerel modelle canlı çeviri testi (yalnız --canli ile)")
    model = config.getoption("--model")
    if model:
        os.environ["EKLE_CEVIRI_MODEL"] = model


def _ollama_yok_nedeni() -> str:
    """`@pytest.mark.ollama` testleri için atlama nedeni; Ollama hazırsa boş döner."""
    if _ATLAMA_ISTENDI:
        return "EKLE_SKIP_OLLAMA=1: canlı Ollama testleri atlandı"
    try:
        from src.ai_local import ollama_client
        if ollama_client.is_available():
            return ""
    except Exception:   # noqa: BLE001 — yoklama hatası testleri düşürmemeli
        pass
    return "Ollama yanıt vermiyor: canlı Ollama testleri atlandı"


def pytest_collection_modifyitems(config, items):
    # Platform işaretleri (SIRA5P S-P1): windows_only → win32 dışında, macos_only → darwin dışında atlanır.
    import sys
    for item in items:
        if "windows_only" in item.keywords and sys.platform != "win32":
            item.add_marker(pytest.mark.skip(reason="yalnız Windows'ta koşar"))
        if "macos_only" in item.keywords and sys.platform != "darwin":
            item.add_marker(pytest.mark.skip(reason="yalnız macOS'ta koşar"))
    ollama_testleri = [i for i in items if "ollama" in i.keywords]
    if ollama_testleri:
        neden = _ollama_yok_nedeni()   # kısa sağlık yoklaması, oturum başına bir kez
        config._ollama_atlanan = len(ollama_testleri) if neden else 0
        if neden:
            atla_ollama = pytest.mark.skip(reason=neden)
            for item in ollama_testleri:
                item.add_marker(atla_ollama)
    if config.getoption("--canli"):
        return
    atla = pytest.mark.skip(reason="Canlı çeviri testi: yalnız --canli seçeneğiyle çalışır")
    for item in items:
        if "canli_ceviri" in item.keywords:
            item.add_marker(atla)


def pytest_report_header(config):
    return "EKLE: Ollama yoklaması, `-m ollama` testleri yanıt yoksa atlanır (EKLE_SKIP_OLLAMA=1 ile zorla)"


def pytest_terminal_summary(terminalreporter, config):
    sayi = getattr(config, "_ollama_atlanan", 0)
    if sayi:
        terminalreporter.write_line(f"EKLE: Ollama yanıt vermediği için {sayi} canlı Ollama testi atlandı")


WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"
OUTPUT_DIR = WORKSPACE / "uyap_cikti_klasoru"


@pytest.fixture(scope="session", autouse=True)
def _ek_word_donusumu_kapali():
    """Testlerde ek belgelerin görünümlü (Word/LibreOffice) dönüşümü KAPALIDIR: Word başlatılmaz, .docx/.doc/.rtf/.odt
    ekleri düz metin yoluna düşer. Dönüşümün kendisini sınayan testler ``@pytest.mark.gercek_word`` taşır."""
    from src.parsers import legacy_petition as lp

    asil = (lp._DonusumOturumu.word_pdf, lp._DonusumOturumu.soffice_pdf)
    mp = pytest.MonkeyPatch()
    mp.setattr(lp._DonusumOturumu, "word_pdf", lambda *a, **k: False)
    mp.setattr(lp._DonusumOturumu, "soffice_pdf", lambda *a, **k: False)
    yield asil
    mp.undo()


@pytest.fixture(autouse=True)
def _gercek_word_isareti(request, monkeypatch, _ek_word_donusumu_kapali):
    if request.node.get_closest_marker("gercek_word"):
        from src.parsers import legacy_petition as lp

        word_pdf, soffice_pdf = _ek_word_donusumu_kapali
        monkeypatch.setattr(lp._DonusumOturumu, "word_pdf", word_pdf)
        monkeypatch.setattr(lp._DonusumOturumu, "soffice_pdf", soffice_pdf)


@pytest.fixture(autouse=True)
def _ollama_korumasi_sifir():
    """Bağlantı reddi koruması süreç geneldir: sahte bağlantı hatası üreten bir testin izi sonraki testi etkilemesin."""
    from src.ai_local import ollama_client

    ollama_client.baglanti_korumasi_sifirla()
    yield
    ollama_client.baglanti_korumasi_sifirla()


@pytest.fixture(scope="session")
def pipeline_result():
    if not PETITION.exists() or not CLIENT_DIR.exists():
        subprocess.run([sys.executable, "setup_test_env.py"], cwd=ROOT, check=True)
    shutil.rmtree(OUTPUT_DIR, ignore_errors=True)

    from src.ai_local import ollama_client
    from src.pipeline import PipelineOptions, run_pipeline

    use_llm = os.environ.get("EKLE_ACCEPTANCE_NO_LLM") != "1" and ollama_client.is_available()
    return run_pipeline(PETITION, CLIENT_DIR, OUTPUT_DIR, options=PipelineOptions(use_llm=use_llm))


@pytest.fixture(scope="session")
def splitter_output(pipeline_result):
    return pipeline_result.segments


@pytest.fixture(scope="session")
def consistency_report(pipeline_result):
    return pipeline_result.consistency_report


@pytest.fixture(scope="session")
def updated_docx_path(pipeline_result):
    return pipeline_result.updated_petition


@pytest.fixture(scope="session")
def match_results(pipeline_result):
    return pipeline_result.matching


@pytest.fixture(scope="session")
def merged_pdf_path(pipeline_result):
    assert pipeline_result.export.merged_pdf is not None, "Birleşik PDF üretilmedi"
    return pipeline_result.export.merged_pdf


@pytest.fixture(scope="session", autouse=True)
def _gercek_istemci_ayarlari_degismemeli():
    """Güvenlik ağı (K34): hiçbir test kullanıcının GERÇEK yapay zekâ uygulaması ayar dosyalarına
    (Claude Desktop/Cursor/VS Code/Gemini; MSIX dahil) yazamaz. Oturum başı/sonu karşılaştırılır."""
    import hashlib

    from src.mcp_server import istemciler

    def anlik() -> dict:
        durum = {}
        for ist in istemciler.ISTEMCILER:
            klasor = istemciler.ayar_klasoru(ist)
            if klasor is None or not klasor.is_dir():
                durum[ist.kimlik] = None
                continue
            icerik = {}
            for dosya in sorted(klasor.glob(ist.dosya_adi + "*")):
                try:
                    icerik[dosya.name] = hashlib.sha256(dosya.read_bytes()).hexdigest()
                except OSError:
                    icerik[dosya.name] = "okunamadi"
            durum[ist.kimlik] = icerik
        return durum

    once = anlik()
    yield
    sonra = anlik()
    assert sonra == once, ("Testler kullanıcının GERÇEK yapay zekâ uygulaması ayar dosyasını değiştirdi: "
                           f"{[k for k in sonra if sonra[k] != once[k]]} — fikstür ortamı yalıtılmalı "
                           "(APPDATA/LOCALAPPDATA/USERPROFILE → tmp_path).")
