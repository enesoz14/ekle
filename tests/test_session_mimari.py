"""Başlık 3 — U7 mimari bekçi testi.

Arayüz, oturum API'sine taşındı (strangler): mutasyon çağrıları artık `self.session` üzerinden
yapılır. Bu test, geri dönüşü (regresyon) yakalar:

* `src/ui/` altındaki TÜM `.py` dosyalarında (`dialogs/`, `widgets/`, `controller.py` dahil)
  yasaklı `ctl.<mutasyon>(` / `controller.<mutasyon>(` çağrısı GEÇMEZ. Tarama listesi ELLE
  yazılmaz (D8/KUSUR-7): yeni bir arayüz dosyası eklendiğinde bekçi onu da kendiliğinden denetler.
  Desen `self.ctl.` ile sınırlı değildir; çıplak `ctl.` ve `controller.` adları da yakalanır.
* `src/session.py` arayüz/HTTP kütüphanesi içe aktarmaz (motor çekirdeği masaüstünden bağımsız,
  uygulama %100 lokal).
* `src/mcp_server/` (Başlık 4) arayüz katmanını (`src.ui`, PyQt6) içe aktarmaz; dava işlemleri
  yalnız `CaseSession` üzerinden yürür (MCP sunucusu GUI olmadan, `EkleController` olmadan
  çalışır). Tarama listesi yine elle yazılmaz: pakete eklenen yeni modül de denetlenir.

Tek istisna (U4c): `match_tree.py` içinde `session=None` geriye uyum dalı
bilinçli olarak korunuyor; o dosya için test `xfail(strict=False)` ile işaretlendi ve geriye uyum
dalının sessizce çürümemesi ayrıca denetleniyor.

`src/` DEĞİŞMEZ — bu dosya yalnız metin/`ast` denetimi yapar, uygulama kodu çalıştırmaz.
"""

from __future__ import annotations

import re
from pathlib import Path

PROJE_KOK = Path(__file__).resolve().parents[1]
UI_KOK = PROJE_KOK / "src" / "ui"
WIDGETS_KOK = UI_KOK / "widgets"
SESSION_DOSYA = PROJE_KOK / "src" / "session.py"
MCP_KOK = PROJE_KOK / "src" / "mcp_server"
#: Dava işi yapan MCP modülleri: `CaseSession` içe aktarmak zorunda (EkleController'a dokunmaz).
MCP_OTURUM_MODULLERI = ("server.py", "araclar.py", "onay.py")

# Yasaklı mutasyon yöntemleri (U2–U5'te oturuma taşınanlar).
MUTASYON_YONTEMLERI = (
    "analyze_petition",
    "apply_decisions",
    "apply_foreign_answer",
    "accept_suggestions",
    "index_and_match",
    "run_analysis",
    "replace_match",
    "undo_last_replace",
    "set_status",
    "set_translate",
    "set_translate_all",
    "move_match",
    "add_unmatched_as_annex",
    "translate_and_export",
)

# D8/KUSUR-7: desen yalnız `self.ctl.` biçimini değil çıplak `ctl.` / `controller.` adlarını da
# yakalar (`\b` sayesinde `foo_ctl.` gibi adlar yanlış eşleşmez).
MUTASYON_DESEN = re.compile(
    r"(?:\bctl|\bcontroller)\.(" + "|".join(MUTASYON_YONTEMLERI) + r")\("
)

# U4b KARAR_BEKLİYOR dosyaları: kapanış kararı U4c; geriye uyum dalı bilinçli korunuyor.
GERIYE_UYUM_NEDENI = (
    "U4c kararı: MatchTree `session=None` iken `ctl` yolunu geriye uyum için koruyor; "
    "çağrılar `# geriye uyum (session=None)` yorumlu."
)

YASAK_ICE_AKTARIM_DESEN = re.compile(
    r"^\s*(?:import|from)\s+(?:PyQt6|PyQt5|requests|httpx|urllib)\b",
    re.MULTILINE,
)

# MCP katmanı (Başlık 4) masaüstü arayüzüne bağlanamaz: ne `src.ui` ne de Qt içe aktarılır.
YASAK_MCP_ICE_AKTARIM_DESEN = re.compile(
    r"^\s*(?:import|from)\s+(?:src\.ui\b|PyQt6\b|PyQt5\b|src\s+import\s+ui\b)",
    re.MULTILINE,
)


def _ui_dosyalari() -> list[Path]:
    """`src/ui/` altındaki TÜM gerçek Python modülleri (alt klasörler dahil, `__init__` hariç).

    Liste elle yazılmaz: `dialogs/` ya da yeni bir alt klasör eklendiğinde bekçi onu da tarar.
    """
    return sorted(p for p in UI_KOK.rglob("*.py") if p.name != "__init__.py")


def _ihlaller(metin: str) -> list[str]:
    """Metindeki yasaklı mutasyon çağrılarını `satır no + eşleşme` olarak döner."""
    return [
        f"satır {i}: {m.group(0)}"
        for i, satir in enumerate(metin.splitlines(), 1)
        for m in MUTASYON_DESEN.finditer(satir)
    ]


# --------------------------------------------------------------------------- #
# 1) main_window: `.ctl.<mutasyon>(` kalmadı
# --------------------------------------------------------------------------- #


def test_main_window_mutasyon_cagrisi_yok() -> None:
    """`main_window.py` mutasyon çağrılarını oturum üzerinden yapar."""
    metin = (UI_KOK / "main_window.py").read_text(encoding="utf-8")
    bulunan = [m.group(0) for m in MUTASYON_DESEN.finditer(metin)]
    assert bulunan == [], f"main_window.py'de oturuma taşınmamış çağrı(lar): {bulunan}"


# --------------------------------------------------------------------------- #
# 2) src/ui: tüm dosyalar (elle liste yok) — match_tree.py geriye uyum dalı istisnası
# --------------------------------------------------------------------------- #


def test_ui_dosyalari_bulundu() -> None:
    """Bekçi testi boş küçük küme üzerinde dönmesin; alt klasörler de taranıyor."""
    adlar = {p.name for p in _ui_dosyalari()}
    assert "main_window.py" in adlar
    assert "controller.py" in adlar
    assert "match_tree.py" in adlar
    assert "replace_dialog.py" in adlar, "dialogs/ alt klasörü taranmıyor"
    assert len(adlar) >= 8, sorted(adlar)


def test_tum_ui_dosyalarinda_mutasyon_cagrisi_yok() -> None:
    """`src/ui/` altındaki her dosya mutasyonları oturum üzerinden yapar.

    Tek istisna U4c kararıyla korunan `match_tree.py` geriye uyum dalıdır; orada kalan
    satırların `# geriye uyum (session=None)` ile işaretli olması ayrı testle denetlenir.
    """
    ihlaller: dict[str, list[str]] = {}
    for yol in _ui_dosyalari():
        metin = yol.read_text(encoding="utf-8")
        if yol.name == "match_tree.py":
            satirlar = [s for s in metin.splitlines() if MUTASYON_DESEN.search(s)]
            isaretsiz = [s.strip() for s in satirlar if "geriye uyum" not in s]
            if isaretsiz:
                ihlaller[yol.name + " (işaretsiz geriye uyum satırı)"] = isaretsiz
            continue
        bulunan = _ihlaller(metin)
        if bulunan:
            ihlaller[str(yol.relative_to(PROJE_KOK))] = bulunan
    assert ihlaller == {}, f"oturuma taşınmamış çağrı(lar): {ihlaller}"


def test_desen_ciplak_ctl_ve_controller_adlarini_yakalar() -> None:
    """Gevşetilen desen `self.ctl.` yanında `ctl.` / `controller.` biçimlerini de yakalar.

    Kusuru gösteren test: eski `.ctl.` deseni bu satırları KAÇIRIYORDU (D8/KUSUR-7).
    """
    yakalanmasi_gereken = [
        "        self.ctl.set_translate(mid, True)",
        "        ctl.set_translate(mid, True)",
        "        controller.move_match(mid, 2, 0)",
        "        self.controller.set_status(mid, durum)",
    ]
    for satir in yakalanmasi_gereken:
        assert MUTASYON_DESEN.search(satir), f"desen kaçırdı: {satir.strip()}"
    # Yanlış eşleşme olmamalı: adı `ctl` ile biten başka bir nesne.
    assert not MUTASYON_DESEN.search("        self.arac_ctl.set_translate(mid, True)")


def test_match_tree_geriye_uyum_dali_isaretli() -> None:
    """`match_tree.py`'de kalan `ctl.<mutasyon>(` satırları geriye uyum olarak işaretli.

    U4c kararı gereği `session=None` dalı korunuyor; işaretsiz bir çağrı eklenirse
    (yani yeni bir mutasyon doğrudan `ctl` üzerinden yapılırsa) bu test kırılır.
    """
    metin = (WIDGETS_KOK / "match_tree.py").read_text(encoding="utf-8")
    satirlar = [
        satir
        for satir in metin.splitlines()
        if MUTASYON_DESEN.search(satir)
    ]
    assert satirlar, "match_tree.py'de hiç geriye uyum dalı yok — U4c kararı değiştiyse testi güncelle"
    for satir in satirlar:
        assert "geriye uyum" in satir, f"işaretsiz mutasyon çağrısı: {satir.strip()}"


# --------------------------------------------------------------------------- #
# 3) session: arayüz/HTTP bağımlılığı yok
# --------------------------------------------------------------------------- #


def test_session_yasakli_ice_aktarim_yapmaz() -> None:
    """`src/session.py` PyQt6/requests/httpx/urllib.request içe aktarmaz."""
    metin = SESSION_DOSYA.read_text(encoding="utf-8")
    bulunan = [m.group(0).strip() for m in YASAK_ICE_AKTARIM_DESEN.finditer(metin)]
    assert bulunan == [], f"session.py yasaklı içe aktarma(lar): {bulunan}"


def test_mcp_katmani_arayuz_ice_aktarmaz() -> None:
    """`src/mcp_server/` altındaki hiçbir modül `src.ui`/PyQt6 içe aktarmaz.

    Liste elle yazılmaz: pakete eklenen yeni modül de kendiliğinden denetlenir. MCP sunucusu
    masaüstü uygulaması olmadan (GUI açmadan) çalışabilmelidir.
    """
    dosyalar = sorted(MCP_KOK.rglob("*.py"))
    assert dosyalar, f"MCP paketi bulunamadı: {MCP_KOK}"
    ihlaller: dict[str, list[str]] = {}
    for yol in dosyalar:
        metin = yol.read_text(encoding="utf-8")
        bulunan = [m.group(0).strip() for m in YASAK_MCP_ICE_AKTARIM_DESEN.finditer(metin)]
        if bulunan:
            ihlaller[str(yol.relative_to(PROJE_KOK))] = bulunan
    assert ihlaller == {}, f"MCP katmanında arayüz içe aktarması: {ihlaller}"


def test_mcp_katmani_dava_islemlerini_yalniz_oturumla_yapar() -> None:
    """Dava işi yapan MCP modülleri `CaseSession` içe aktarır; `EkleController`'a dokunmaz.

    MCP araçları dava durumunu yalnız oturum API'si (`src.session.CaseSession`) üzerinden
    değiştirebilir (Başlık 4 kuralı); doğrudan arayüz denetleyicisine bağlanmak yasaktır.
    """
    for ad in MCP_OTURUM_MODULLERI:
        yol = MCP_KOK / ad
        assert yol.is_file(), f"MCP modülü yok: {yol}"
        metin = yol.read_text(encoding="utf-8")
        assert re.search(r"^from src\.session import .*\bCaseSession\b", metin, re.M), (
            f"{ad}: `CaseSession` içe aktarılmıyor (dava işlemleri oturum üzerinden yapılmalı)")
        assert "EkleController" not in metin, f"{ad}: arayüz denetleyicisine bağlanmış"


def test_session_motoru_arayuzsuz_kullanilabilir() -> None:
    """`src.session` içe aktarıldığında PyQt6 yüklenmez (ayrı süreçte denetim)."""
    import subprocess
    import sys

    kod = "import src.session, sys; print('PyQt6' in sys.modules)"
    sonuc = subprocess.run(
        [sys.executable, "-c", kod],
        cwd=str(PROJE_KOK),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert sonuc.returncode == 0, sonuc.stderr
    assert sonuc.stdout.strip().endswith("False"), sonuc.stdout
