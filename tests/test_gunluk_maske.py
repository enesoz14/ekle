"""Günlük dosyasında belge, dilekçe, klasör, kişi adı ve belge içeriği bulunmaz; ekran akışı gerçek adları gösterir."""

from __future__ import annotations

import ast
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from src import gunluk_maske as gm
from src import logging_setup

KOK = Path(__file__).resolve().parents[1]
log = logging.getLogger("ekle.test_maske")


@pytest.fixture()
def gunluk(tmp_path):
    """(dosya metnini okuyan işlev, ekran satırları): gerçek dosya işleyicisi + "Ayrıntılar" köprüsü."""
    gm.sifirla()
    dosya = tmp_path / "gunluk" / "ekle.log"
    kok = logging.getLogger()
    eski_duzey = kok.level
    logging_setup.setup_file_logging(dosya)
    ekran: list[str] = []
    kopru = logging_setup.attach_callback(ekran.append)
    yield (lambda: dosya.read_text(encoding="utf-8")), ekran
    logging_setup.detach(kopru)
    for h in [h for h in kok.handlers if getattr(h, "baseFilename", "") == str(dosya.resolve())]:
        kok.removeHandler(h)
        h.close()
    kok.setLevel(eski_duzey)
    gm.sifirla()


def _yok(metin: str, adlar) -> list[str]:
    dosya = gm._katla(unicodedata.normalize("NFC", metin))
    return [a for a in adlar if gm._katla(unicodedata.normalize("NFC", a)) in dosya]


def test_uctan_uca_ornek_davada_ad_yok(gunluk, tmp_path):
    from src.session import CaseSession
    from src.ui.controller import EkleController

    oku, ekran = gunluk
    dava = tmp_path / "Zeynep Karabulut Dosyası"
    shutil.copytree(KOK / "test_data" / "client_folder", dava / "Müvekkil Evrakı Karabulut")
    dilekce = dava / "Karabulut cevap dilekçesi.docx"
    shutil.copy(KOK / "test_data" / "dilekce_ornek.docx", dilekce)
    arayuz = logging.getLogger("ekle.ui")

    def ilerleme(_adim, ileti):                      # ana pencerenin yaptığı gibi
        arayuz.info("   %s", ileti)

    oturum = CaseSession(EkleController(use_llm=False))
    oturum.open_case(dilekce, dava / "Müvekkil Evrakı Karabulut", tmp_path / "Çıktı Karabulut")
    oturum.analyze(ilerleme)
    oturum.decide(apply_fix=True, add_table=True, accept_suggestions=True, progress=ilerleme)
    oturum.index_and_match(ilerleme)
    oturum.export(progress=ilerleme)
    kayit = oturum.save()
    gm.sifirla()                                     # program yeniden açıldı: adlar kayıtlı davadan öğrenilir
    yeni, _ = CaseSession.load(kayit, EkleController(use_llm=False))
    yeni.export(progress=ilerleme)

    belgeler = [p.name for p in (KOK / "test_data" / "client_folder").iterdir()] + ["invoice_INV-2024-118.pdf"]
    adlar = belgeler + [Path(b).stem for b in belgeler]
    adlar += [dilekce.name, dilekce.stem, "Karabulut", "Müvekkil Evrakı", str(tmp_path)]
    # tek sözcüklü başlık ("İhtarname") belge türü adıyla aynıdır, kimlik taşımaz
    adlar += [a.title for a in yeni.engine.analysis.annexes if len(a.title.split()) > 1]
    adlar += [p.name for p in (tmp_path / "Çıktı Karabulut").rglob("*.pdf") if p.name.startswith("EK-")]
    kullanici = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(kullanici) >= 3:
        adlar.append(kullanici)
    metin = oku()
    kalan = _yok(metin, adlar)
    satirlar = [s for s in metin.splitlines() if _yok(s, kalan)]
    assert not kalan, f"günlükte kalan: {kalan[:8]}\n" + "\n".join(satirlar[:8])
    assert "[belge-" in metin and "[dilekçe-" in metin
    akis = "\n".join(ekran)
    assert "kira_sozlesmesi.pdf" in akis and "Karabulut cevap dilekçesi.docx" in akis
    if os.environ.get("EKLE_MASKE_ORNEK"):           # okunurluk örneği (elle bakmak için)
        Path(os.environ["EKLE_MASKE_ORNEK"]).write_text(metin, encoding="utf-8")


ZOR_ADLAR = [
    "Ali Veli Kira Sözleşmesi.pdf",
    "İŞÇİLİK ALACAĞI IŞIK.docx",
    unicodedata.normalize("NFD", "Güneş Öztürk ihtarnamesi.pdf"),
    "Rapor (son hali) [2].pdf",
    "Ayşe'nin dekontu.jpg",
    "Çok " + "uzun " * 30 + "adlı belge.pdf",
    "Ankara.pdf",
    "Ankara Tapu Senedi.pdf",
    "Mehmet\u00a0Demir\u00a0vekaletname.udf",
]


def test_zor_adlar(gunluk):
    oku, ekran = gunluk
    for ad in ZOR_ADLAR:
        gm.belge_adi_kaydet(ad)
    for ad in ZOR_ADLAR:
        log.info("Tarandı: %s, bitti", ad)
        log.info("büyük harfle %s", ad.replace("i", "İ").upper())
        log.info("uzantısız %s. ve listede %r", Path(ad).stem, [ad])
        log.warning("Açılamadı: %s", unicodedata.normalize("NFC", ad).replace("\u00a0", " "))
    metin = oku()
    parcalar = ["Veli", "Sözleşmesi", "IŞIK", "Öztürk", "son hali", "dekontu", "uzun", "Ankara", "Tapu", "Demir"]
    assert not _yok(metin, parcalar), metin
    assert gm.belge_adi_kaydet("Ankara.pdf") == "[belge-7.pdf]"            # aynı ad aynı etiket
    assert "[belge-7.pdf]" in metin and "[belge-8.pdf]" in metin
    assert "Tapu Senedi" in "\n".join(ekran)


def test_gizli_ekranda_gorunur_dosyada_sayi(gunluk):
    oku, ekran = gunluk
    log.info("Atıf: %r, başlıklar %s", gm.gizli("Hasan Kaya borçludur"), [gm.gizli("Fatma Ak")])
    log.info(gm.gizli("Davalı Hasan Kaya"))
    log.info("Hata: %s", gm.gizli_hata(KeyError("Hasan Kaya")))
    metin = oku()
    assert not _yok(metin, ["Hasan", "Fatma"]), metin
    assert "[metin: 20 karakter]" in metin and "KeyError [metin:" in metin
    assert "Hasan Kaya borçludur" in "\n".join(ekran) and "Fatma Ak" in "\n".join(ekran)


def test_istisna_izi(gunluk, tmp_path):
    oku, _ = gunluk
    yol = tmp_path / "Selin Aksoy Boşanma" / "nüfus kaydı.pdf"

    def patlat():
        raise OSError(13, "Permission denied", str(yol))

    for hata in (patlat, lambda: (_ for _ in ()).throw(ValueError(f"Okunamadı: {yol} (Selin Aksoy Boşanma)"))):
        gm.klasor_kaydet(yol.parent)
        try:
            hata()
        except (OSError, ValueError):
            log.exception("İşlem başarısız")
    metin = oku()
    assert not _yok(metin, ["Selin", "Aksoy", "nüfus", str(tmp_path)]), metin
    assert 'File "tests' in metin and "test_gunluk_maske.py\", line " in metin and "in patlat" in metin
    assert "PermissionError" in metin and "[yol" in metin


@pytest.mark.parametrize("ham, yasak", [
    (r"açılamadı: C:\Users\ornekavukat\Desktop\Nur Şahin\tapu.pdf", ["ornekavukat", "Şahin", "tapu"]),
    (r"açılamadı: 'C:\\Users\\ornekavukat\\Nur Şahin\\evrak'", ["ornekavukat", "Şahin", "evrak"]),
    (r"ağ: \\sunucu\ortak\Nur Şahin\klasör", ["sunucu", "Şahin"]),
    ("Mac: /Users/nursahin/Documents/Nur Şahin/tapu.PDF bitti", ["nursahin", "Şahin", "tapu"]),
    ("disk /Volumes/Arsiv/Nur Şahin", ["Arsiv", "Şahin"]),
    ("ek dosya tapu_senedi.pdf ve (dekont.JPG) okunamadı", ["tapu_senedi", "dekont"]),
    ("'Nur'un-tapusu.docx' eklendi", ["tapusu"]),
])
def test_kaydedilmemis_yol_ve_ad(ham, yasak):
    gm.sifirla()
    assert not _yok(gm.maskele(ham), yasak), gm.maskele(ham)


@pytest.mark.parametrize("satir", [
    "günlük dosyası ekle.log, sürüm latest.json, ayar perf.json",
    "Word .doc/.docx okunamadı",
    "LLM generate [qwen2.5:14b] 1.2 sn",
    "Ollama kapalı: http://localhost:11434/api/tags",
    "Eşleştirme: 4 eşleşme, 2 açıkta belge, 0.4 sn",
])
def test_program_adlari_bozulmaz(satir):
    gm.sifirla()
    assert gm.maskele(satir) == satir


def test_program_dosyasi_goreli_kalir():
    ham = f'  File "{KOK / "src" / "session.py"}", line 5, in load'
    assert gm.maskele(ham) == f'  File "src{os.sep}session.py", line 5, in load'


def test_pydantic_degeri_yazilmaz():
    assert "Hasan" not in gm.maskele("title\n  Input should be int [type=x, input_value='Hasan Kaya', input_type=str]")


def test_bicimleme_hatasinda_ham_satir_yazilmaz(gunluk, monkeypatch):
    oku, _ = gunluk
    monkeypatch.setattr(gm, "maskele", lambda _s: 1 / 0)
    log.info("Belge %s", "Hasan Kaya.pdf")
    assert "gizlenemediği" in oku() and "Hasan" not in oku()


def test_cok_is_parcacigi_ve_hiz(gunluk):
    oku, _ = gunluk

    def yaz(n):
        for i in range(50):
            gm.belge_adi_kaydet(f"kisi{n}_{i} evrakı.pdf")
            log.info("Tarandı: %s", f"kisi{n}_{i} evrakı.pdf")

    isler = [threading.Thread(target=yaz, args=(n,)) for n in range(8)]
    for t in isler:
        t.start()
    for t in isler:
        t.join()
    assert "evrakı" not in oku() and oku().count("Tarandı") == 400

    for i in range(2000):
        gm.belge_adi_kaydet(f"Müvekkil {i} sözleşme eki.pdf")
    basla = time.perf_counter()
    for i in range(1000):
        gm.maskele(f"2026-12-24 10:00:00 INFO MainThread ekle: Tarandı: Müvekkil {i} sözleşme eki.pdf, 3 sayfa")
    assert time.perf_counter() - basla < 1.0


def test_ad_kaydi_sinirli(monkeypatch):
    gm.sifirla()
    monkeypatch.setattr(gm, "EN_COK_AD", 10)
    for i in range(30):
        gm.belge_adi_kaydet(f"belge numara {i}.pdf")
    assert len(gm._adlar) == 10
    gm.sifirla()


def test_kaynakta_fstringli_gunluk_satiri_yok():
    bulunan = []
    for yol in (KOK / "src").rglob("*.py"):
        for n in ast.walk(ast.parse(yol.read_text(encoding="utf-8-sig"))):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.args
                    and n.func.attr in {"debug", "info", "warning", "error", "exception", "critical"}
                    and "log" in ast.unparse(n.func.value).lower() and isinstance(n.args[0], ast.JoinedStr)):
                bulunan.append(f"{yol.name}:{n.lineno}")
    assert not bulunan


def test_mcp_kipinde_stderr_de_maskeli(tmp_path):
    """Bağlı yapay zekâ uygulaması EKLE-mcp'nin stderr'ini kendi günlüğüne kaydeder: orada da ad görünmez."""
    betik = tmp_path / "dene.py"
    betik.write_text(
        "import logging, sys\n"
        "from src import gunluk_maske, logging_setup, main as ana\n"
        "ad = 'Ayşe Örnek vekâletnamesi.pdf'\n"
        "def baslat(argv):\n"
        "    gunluk_maske.belge_adi_kaydet(ad)\n"
        "    logging.getLogger('ekle').info('Tarandı: %s', ad)\n"
        "    return 0\n"
        "ana.mcp_baslat = baslat\n"
        "logging_setup.setup_file_logging = lambda: None\n"
        "sys.exit(ana.main(['--mcp']))\n", encoding="utf-8")
    ortam = dict(os.environ, PYTHONPATH=str(KOK), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(betik)], cwd=KOK, env=ortam, capture_output=True, timeout=60)
    hata = r.stderr.decode("utf-8")
    assert r.returncode == 0, hata
    assert "Tarandı: [belge-1.pdf]" in hata and "Ayşe" not in hata
    assert r.stdout == b""                       # stdout yalnız protokole aittir
