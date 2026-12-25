"""Çeviri seçimi testleri. Ollama gerekmez (use_llm=False)."""

from __future__ import annotations

import math
import os
import re
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pymupdf
import pytest
from PyQt6.QtWidgets import QApplication  # D7k: offscreen arayüz testleri için

from src.models.schemas import ExportMode
from src import sysinfo
from src.ai_local import ollama_client as oc
from src.ui.controller import EkleController

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "test_workspace"
PETITION = WORKSPACE / "Dava_Dilekcesi_Taslak.docx"
CLIENT_DIR = WORKSPACE / "muvekkil_gelen_ham_dosyalar"


@pytest.fixture(scope="module")
def workspace():
    if not PETITION.exists() or not CLIENT_DIR.exists():
        subprocess.run([sys.executable, "setup_test_env.py"], cwd=ROOT, check=True)
    return PETITION, CLIENT_DIR


def _controller(workspace, tmp_path, translate_enabled: bool = True) -> EkleController:
    petition, client = workspace
    ctl = EkleController(use_llm=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = petition, client, tmp_path / "cikti"
    ctl.translate_enabled = translate_enabled
    return ctl


@pytest.fixture()
def ctl(workspace, tmp_path):
    c = _controller(workspace, tmp_path)
    c.run_analysis(lambda kind, ctx: True)
    return c


def _texts(pdf: Path) -> list[str]:
    with pymupdf.open(pdf) as d:
        return [p.get_text("text") for p in d]


def test_set_translate_all_false_only_touches_foreign(ctl):
    foreign = ctl.foreign_matches()
    turkish = [m for m in ctl.matching.matches if not ctl.is_foreign(m)]
    assert foreign and turkish, "test verisi hem yabancı hem Türkçe belge içermeli"
    before_tr = {m.id: m.translate for m in turkish}
    ctl.set_translate_all(False)
    assert ctl.translate_enabled is False
    assert all(m.translate is False for m in foreign)
    assert {m.id: m.translate for m in turkish} == before_tr   # Türkçe belgeler değişmez
    ctl.set_translate_all(True)
    assert all(m.translate is True for m in foreign)
    assert {m.id: m.translate for m in turkish} == before_tr


def test_translation_estimate_counts(ctl, tmp_path, monkeypatch):
    monkeypatch.setenv("EKLE_PERF_FILE", str(tmp_path / "perf.json"))   # ölçüm yok -> donanım varsayımı
    referans = sysinfo.HardwareInfo(cores=10, threads=12, ram_gb=16)
    monkeypatch.setattr(sysinfo, "hardware_profile", lambda refresh=False: referans)
    # D7j: varsayım artık AKTİF çeviri modelinin boyutuna göre yapılır; donanım/Ollama sorgusuna bağlı kalmadan
    # sabitlenir (bu makinede 7B seçiliyse eski 3 token/sn beklentisi kırılıyordu).
    monkeypatch.setattr(oc, "active_translation_model", lambda: "qwen2.5:14b")
    ctl.set_translate_all(True)
    foreign = ctl.foreign_matches()
    n, pages, minutes = ctl.translation_estimate()
    assert n == len(foreign) > 0
    assert pages == sum(b - a + 1 for a, b in (ctl.page_range(m) for m in foreign))
    beklenen_tps = sysinfo.default_tokens_per_sec(referans, "qwen2.5:14b")
    assert minutes == math.ceil(pages * sysinfo.seconds_per_page(beklenen_tps) / 60) and minutes > 0
    # tek belge kapatılınca sayılar düşer
    off = foreign[0]
    ctl.set_translate(off.id, False)
    n2, pages2, _ = ctl.translation_estimate()
    a, b = ctl.page_range(off)
    assert n2 == n - 1 and pages2 == pages - (b - a + 1)
    assert ctl.untranslated_foreign() == [off]
    # hepsi kapalı
    ctl.set_translate_all(False)
    assert ctl.translation_estimate() == (0, 0, 0)
    assert len(ctl.untranslated_foreign()) == len(foreign)


def test_translation_estimate_ignores_already_translated(ctl):
    ctl.set_translate_all(True)
    done = ctl.foreign_matches()[0]
    ctl.translations[done.id] = object()   # çevrilmiş sayılır
    n, _, _ = ctl.translation_estimate()
    assert n == len(ctl.foreign_matches()) - 1
    del ctl.translations[done.id]


def test_export_without_translation_stamps_plain_and_warns(ctl):
    ctl.set_translate_all(False)
    res = ctl.translate_and_export(ExportMode.SINGLE_MERGED)
    texts = _texts(res.merged_pdf)
    joined = "\n".join(texts)
    assert re.search(r"EK-3 Belge No\. 1(?!\s*(TR|Orijinal))", joined)
    assert re.search(r"EK-3 Belge No\. 2(?!\s*(TR|Orijinal))", joined)
    assert not re.search(r"EK-3 Belge No\. \d+\s*(TR|Orijinal)", joined)
    assert not re.search(r"EK-\d+\s+(TR|Orijinal)", joined)
    assert not ctl.translations   # hiçbir çeviri üretilmedi
    assert any("çevrilmeden" in w for w in res.warnings)
    # tek belgeli yabancı ek: çevirisiz damga 'EK-N' (TR/Orijinal yok)
    assert re.search(r"EK-4(?!\s*Belge)(?!\s*(TR|Orijinal))", joined)


def test_mixed_translation_sequence(ctl):
    ek3 = ctl.matching.for_annex(3)
    assert len(ek3) == 2 and all(ctl.is_foreign(m) for m in ek3)
    ctl.set_translate_all(True)
    ctl.set_translate(ek3[1].id, False)   # 2. belge çevrilmez
    res = ctl.translate_and_export(ExportMode.SINGLE_MERGED)
    texts = _texts(res.merged_pdf)

    def first(s: str, start: int = 0) -> int:
        return next((i for i in range(start, len(texts)) if s in texts[i]), -1)

    i_tr = first("EK-3 Belge No. 1 TR")
    i_or = first("EK-3 Belge No. 1 Orijinal")
    i_2 = next((i for i, t in enumerate(texts) if re.search(r"EK-3 Belge No\. 2(?!\s*(TR|Orijinal))", t)), -1)
    assert -1 not in (i_tr, i_or, i_2), (i_tr, i_or, i_2)
    assert i_tr < i_or < i_2
    assert first("EK-3 Belge No. 2 TR") == -1 and first("EK-3 Belge No. 2 Orijinal") == -1
    assert any("1 yabancı" in w and "çevrilmeden" in w for w in res.warnings)


def test_choice_before_analysis_stays_off_after_analysis(workspace, tmp_path):
    c = _controller(workspace, tmp_path, translate_enabled=False)
    c.run_analysis(lambda kind, ctx: True)
    assert c.translate_enabled is False
    foreign = c.foreign_matches()
    assert foreign and all(m.translate is False for m in foreign)
    assert c.translation_estimate() == (0, 0, 0)
    # kullanıcı belge bazında yeniden açabilir; tümünü açmak da çalışır
    c.set_translate(foreign[0].id, True)
    assert c.translation_estimate()[0] == 1


def test_window_checkbox_before_analysis(workspace, tmp_path):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    from src.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ctl = _controller(workspace, tmp_path)
    win = MainWindow(ctl, answer=lambda k, c: True, poll_ollama=False, show_summary=False)
    win.resize(1440, 900)
    win.show()
    win.export_panel.translate_check.setChecked(False)   # analizden önce kapat
    assert ctl.translate_enabled is False
    win.run_analysis_sync()
    app.processEvents()
    assert win.export_panel.translate_check.isChecked() is False
    foreign = ctl.foreign_matches()
    assert foreign and all(not m.translate for m in foreign)
    assert "çevrilmeden" in win.export_panel.translate_info.text()
    # ağaçta yabancı satırların 'Çevir' kutusu kapalı, Türkçe satırda kutu yok
    seen_foreign = seen_tr = 0
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            item = top.child(j)
            m = ctl.match_by_id(item.data(0, Qt.ItemDataRole.UserRole))
            if m is None:
                continue
            if ctl.is_foreign(m):
                assert item.checkState(5) == Qt.CheckState.Unchecked
                seen_foreign += 1
            else:
                assert item.data(5, Qt.ItemDataRole.CheckStateRole) is None
                assert item.text(5) == "—"
                seen_tr += 1
    assert seen_foreign and seen_tr
    # kutuyu tekrar açınca yabancılar açılır ve bilgi metni çevrilecek sayıyı gösterir
    win.export_panel.translate_check.setChecked(True)
    assert all(m.translate for m in foreign)
    assert "çevrilecek" in win.export_panel.translate_info.text()
    win.close()


# ------------------------------------------------------------------ "Çeviri ve analiz" ayarı (D7k)
REFERANS_KART = ("RTX 4090", 24.0)   # "yüksek kalite" uygun donanım (ekran kartı >= 10 GB)


def _ayarlar():
    """Testlerin okuduğu ayar deposu: geçici INI dosyası (gerçek kayıt defteri DEĞİL)."""
    from PyQt6.QtCore import QSettings

    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "EKLE", "EKLE")


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """B2: dosyadaki BÜTÜN testlerde ayarlar geçici INI dosyasına yönlendirilir.

    Qt, Windows'ta ``QSettings("EKLE", "EKLE")`` kurucusunda ``setDefaultFormat`` çağrısına uymayıp gerçek kayıt
    defterini (``HKCU\\Software\\EKLE\\EKLE``) kullanıyor — okurken bile anahtarı oluşturur, seçim değişince yazar.
    Bu yüzden panelin kullandığı ``QSettings`` sembolü geçici INI üreten bir fabrikayla değiştirilir."""
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


@pytest.fixture()
def kalite_ortami(tmp_path, monkeypatch, qsettings_izole):
    """Donanım ve model seçimi sabitlenir: testler makineden ve Ollama'dan bağımsız kalır.
    Ayarların geçici klasöre yönlendirilmesi ``qsettings_izole`` fikstüründen gelir."""
    from src.ai_local import model_secimi

    monkeypatch.setattr(oc, "_ceviri_kalite", model_secimi.TERCIH_OTOMATIK)
    monkeypatch.setattr(oc, "_secim_onbellegi", [])
    referans = sysinfo.HardwareInfo(cores=10, threads=12, ram_gb=32, gpu_name=REFERANS_KART[0],
                                    gpu_vram_gb=REFERANS_KART[1])
    monkeypatch.setattr(sysinfo, "hardware_profile", lambda refresh=False: referans)
    monkeypatch.setattr(oc, "aktif_model_secimi",
                        lambda: model_secimi.ModelSecimi("qwen2.5:14b", "qwen2.5:14b", "", False))


def test_kalite_secenekleri_uc_taneli_ve_model_adi_yok(kalite_ortami):
    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841 — başvuru tutulmazsa çöker
    p = ExportPanel()
    assert p.kalite_combo.count() == 3
    assert [p.kalite_combo.itemData(i) for i in range(3)] == ["otomatik", "hizli", "yuksek"]
    assert [p.kalite_combo.itemText(i) for i in range(3)] == ["Otomatik (önerilen)", "Hızlı", "Yüksek kalite"]
    assert p.kalite() == "otomatik"
    assert all("qwen" not in p.kalite_combo.itemText(i).lower() for i in range(3))


def test_yuksek_kalite_uygunsuz_bilgisayarda_pasif(kalite_ortami, monkeypatch):
    """B3: uygunluk denetimi kurulumda DEĞİL, olay döngüsünde (QTimer.singleShot(0, ...)) yapılır."""
    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841
    # ekran kartı yok, RAM 8 GB -> "yüksek kalite" izinli değil
    monkeypatch.setattr(sysinfo, "hardware_profile",
                        lambda refresh=False: sysinfo.HardwareInfo(cores=4, threads=4, ram_gb=8))
    p = ExportPanel()
    i = p.kalite_combo.findData("yuksek")
    # kurulum anında seçenek varsayılan durumda (etkin) kalır; arayüz donmaz
    assert p.kalite_combo.model().item(i).isEnabled() is True
    app.processEvents()                                  # ertelenmiş gerçek denetim çalışır
    assert p.kalite_combo.model().item(i).isEnabled() is False
    # uygun donanımda seçenek etkin kalır
    monkeypatch.setattr(sysinfo, "hardware_profile",
                        lambda refresh=False: sysinfo.HardwareInfo(cores=10, threads=12, ram_gb=32,
                                                                   gpu_name=REFERANS_KART[0],
                                                                   gpu_vram_gb=REFERANS_KART[1]))
    p2 = ExportPanel()
    app.processEvents()
    assert p2.kalite_combo.model().item(i).isEnabled() is True


def test_kurulum_aninda_donanim_ve_model_sorgusu_yapilmaz(kalite_ortami, monkeypatch):
    """B3: panel kurulurken `hardware_profile` ve `list_models` çağrılmaz (Ollama kapalıyken ~2,6 sn donma);
    ikisi de ertelenmiş denetimde çalışır."""
    from src.ai_local import model_secimi
    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841
    sayac = {"donanim": 0, "liste": 0}
    onceki_hw = sysinfo.hardware_profile                 # fikstürün sabit donanımı (hızlı)
    monkeypatch.setattr(
        sysinfo, "hardware_profile",
        lambda refresh=False: (sayac.__setitem__("donanim", sayac["donanim"] + 1), onceki_hw(refresh))[1])
    monkeypatch.setattr(
        oc, "list_models",
        lambda timeout=5.0: (sayac.__setitem__("liste", sayac["liste"] + 1), [])[1])
    monkeypatch.setattr(oc, "_secim_onbellegi", [])
    monkeypatch.setattr(oc, "aktif_model_secimi", oc._secim_hesapla)   # gerçek seçim yolu (donanım + liste)

    p = ExportPanel()                                   # noqa: F841
    assert sayac == {"donanim": 0, "liste": 0}          # kurulumda hiçbir sorgu yok
    app.processEvents()                                 # ertelenmiş denetim
    assert sayac["donanim"] >= 1 and sayac["liste"] >= 1
    assert isinstance(oc.aktif_model_secimi(), model_secimi.ModelSecimi)


def test_kalite_secimi_ollama_clienti_besler(kalite_ortami):
    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841
    p = ExportPanel()
    p.kalite_combo.setCurrentIndex(p.kalite_combo.findData("hizli"))
    assert p.kalite() == "hizli"
    assert oc.ceviri_kalite() == "hizli"                 # seçim çeviri/analiz katmanına geçti
    p.kalite_combo.setCurrentIndex(p.kalite_combo.findData("otomatik"))
    assert oc.ceviri_kalite() == "otomatik"


def test_kalite_ayari_kaydedilir_ve_acilista_okunur(kalite_ortami):
    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841
    p = ExportPanel()
    p.kalite_combo.setCurrentIndex(p.kalite_combo.findData("hizli"))
    assert _ayarlar().value("ceviri_kalite") == "hizli"   # B2: yazım geçici INI dosyasına
    oc.set_ceviri_kalite("otomatik")                     # uygulama yeniden açılmış gibi
    p2 = ExportPanel()
    assert p2.kalite() == "hizli" and oc.ceviri_kalite() == "hizli"


def test_hizli_mod_notu_gorunur_ve_gizli(kalite_ortami, monkeypatch):
    from src.ai_local import model_secimi
    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841
    p = ExportPanel()
    assert p.kalite_not.isHidden() is True               # hızlı model etkin değil -> not yok
    monkeypatch.setattr(oc, "aktif_model_secimi",
                        lambda: model_secimi.ModelSecimi("qwen2.5:7b", "qwen2.5:7b", "Hızlı mod seçildi.", True))
    # B2: ayarlar izole olduğundan kutu zaten "otomatik"te; aynı indeksi kurmak sinyal üretmez,
    # bu yüzden not tazeleme doğrudan çağrılır (seçim değişimiyle aynı yol: _kalite_degisti -> _kalite_uygula).
    p.kalite_combo.setCurrentIndex(p.kalite_combo.findData("otomatik"))
    p._kalite_degisti()
    assert p.kalite_not.isHidden() is False
    assert p.kalite_not.text() == "Bu bilgisayarda hızlı modda çalışılıyor."
    assert "qwen" not in p.kalite_not.text().lower()


# ------------------------------------------------------------------ B2: ayar izolasyonu
def _gercek_kayit_degeri():
    """Gerçek ayar deposunun (Windows'ta kayıt defteri) değeri — yalnız okunur, testte karşılaştırılır."""
    from PyQt6.QtCore import QSettings

    return QSettings(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, "EKLE", "EKLE").value("ceviri_kalite")


def test_ayarlar_gercek_kayit_defterine_yazilmaz(qsettings_izole, tmp_path):
    """B2: panelde yapılan seçim geçici INI dosyasına yazılır; gerçek kayıt defterindeki değer DEĞİŞMEZ.

    Testler bu makinedeki gerçek EKLE anahtarına dokunmadığını doğrular (önceki değer ne ise o kalır)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets.export_panel import ExportPanel

    app = QApplication.instance() or QApplication([])   # noqa: F841 — başvuru tutulmazsa çöker
    ini = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "EKLE", "EKLE")
    assert Path(ini.fileName()).parent.parent == tmp_path   # ayarlar geçici klasördeki INI dosyasına bakar
    onceki = _gercek_kayit_degeri()
    p = ExportPanel()
    varsayilan = QSettings("EKLE", "EKLE")
    p.kalite_combo.setCurrentIndex(p.kalite_combo.findData("hizli"))

    assert ini.value("ceviri_kalite") == "hizli", (varsayilan.format(), QSettings.defaultFormat(), varsayilan.fileName())
    assert _gercek_kayit_degeri() == onceki, (varsayilan.fileName(), varsayilan.format())  # gerçek kayıt defteri değişmedi
