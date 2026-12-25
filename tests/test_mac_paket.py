"""Mac paketi ve Mac'e özgü küçük davranışlar (sahte platformla Windows'ta da koşar; ağ ve gerçek ayar yok)."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from src import plat
from src.plat import yollar

KOK = Path(__file__).resolve().parents[1]


def _oku(*parcalar: str) -> str:
    return KOK.joinpath(*parcalar).read_text(encoding="utf-8")


def _betik(ad: str):
    tanim = importlib.util.spec_from_file_location(ad, KOK / "packaging" / f"{ad}.py")
    modul = importlib.util.module_from_spec(tanim)
    tanim.loader.exec_module(modul)
    return modul


def test_mac_paketinde_lisans_dosyalari_var():
    spec = _oku("packaging", "ekle_mac.spec")
    assert '"LICENSE"' in spec and '"UCUNCU_TARAF_LISANSLARI.txt"' in spec
    assert '*((str(d), ".") for d in LISANSLAR)' in spec
    assert "NSHumanReadableCopyright" in spec and "AGPL-3.0-or-later" in spec
    betik = _oku("packaging", "build_mac.sh")
    assert betik.index("mac_lisans.py") < betik.index("codesign --force --deep")    # ekleme imzadan önce
    assert "mac_dene.sh" in betik and "mac_ekran.py" in betik and "mac_denetle.py" in betik
    assert "mac_uctan_uca.py" in _oku("packaging", "mac_dene.sh")


def test_derleme_betigi_lf_satir_sonlu():
    assert b"\r\n" not in (KOK / "packaging" / "build_mac.sh").read_bytes()
    assert "*.sh text eol=lf" in _oku(".gitattributes")


def test_mac_lisans_bolumu_eksik_metinde_durmaz(tmp_path):
    ml = _betik("mac_lisans")
    uygulama = tmp_path / "EKLE.app"
    kaynaklar = uygulama / "Contents" / "Resources"
    (kaynaklar / "tesseract-lib").mkdir(parents=True)
    (kaynaklar / "tesseract-lib" / "libpng16.16.dylib").write_bytes(b"x")
    (kaynaklar / "UCUNCU_TARAF_LISANSLARI.txt").write_text("ortak liste\n", encoding="utf-8")
    dylibs = uygulama / "Contents" / "Frameworks" / "cv2" / ".dylibs"
    dylibs.mkdir(parents=True)
    (dylibs / "libavcodec.61.dylib").write_bytes(b"x")
    info = tmp_path / "pkgs" / "tesseract-5" / "info"
    (info / "licenses").mkdir(parents=True)
    (info / "licenses" / "LICENSE").write_text("APACHE METNI", encoding="utf-8")
    (info / "index.json").write_text('{"name": "tesseract", "version": "5.5", "license": "Apache-2.0"}',
                                     encoding="utf-8")
    ortam = tmp_path / "conda"
    (ortam / "conda-meta").mkdir(parents=True)
    for ad, kayit in (("tesseract", {"name": "tesseract", "extracted_package_dir": str(info.parent)}),
                      ("libpng", {"name": "libpng", "version": "1.6"})):
        (ortam / "conda-meta" / f"{ad}.json").write_text(json.dumps(kayit), encoding="utf-8")

    assert ml.main(uygulama, [ortam]) == 0
    metin = (kaynaklar / "UCUNCU_TARAF_LISANSLARI.txt").read_text(encoding="utf-8")
    assert metin.startswith("ortak liste") and ml.BASLIK in metin
    assert "tesseract 5.5 (lisans: Apache-2.0" in metin and "APACHE METNI" in metin
    assert f"{ml.BULUNAMADI}: libpng" in metin
    assert "libpng16.16.dylib" in metin and "libavcodec.61.dylib" in metin and "pymupdf-fonts" in metin


def test_is_akisi_secmeli_kosar_ve_eskiyi_iptal_eder():
    yaml = pytest.importorskip("yaml")
    akis = yaml.safe_load(_oku(".github", "workflows", "mac.yml"))
    isler = akis["jobs"]
    assert set(isler) == {"derle", "intel_deneme", "test"}
    assert akis["concurrency"]["cancel-in-progress"] is True
    assert "[yalniz-test]" in isler["derle"]["if"] and "[yalniz-derle]" in isler["test"]["if"]
    assert isler["test"]["timeout-minutes"] <= 35 and isler["intel_deneme"]["timeout-minutes"] <= 10
    assert isler["intel_deneme"]["runs-on"] == "macos-15-intel"
    assert "setup-python" not in str(isler["derle"]) and "check-signature" in str(isler["derle"])
    assert "packaging/mac_kilit.txt" in str(isler["test"])
    saklama = [a["with"]["retention-days"] for i in isler.values() for a in i["steps"]
               if "upload-artifact" in a.get("uses", "")]
    assert saklama and set(saklama) == {5}


@pytest.mark.parametrize("betik", ["build_mac.sh", "mac_dene.sh"])
def test_betik_soz_dizimi(betik):
    bash = shutil.which("bash")
    if os.name == "nt":                     # System32\\bash.exe (WSL) değil, Git Bash
        git = shutil.which("git")
        adaylar = (k / "bin" / "bash.exe" for k in Path(git).resolve().parents) if git else ()
        bash = next((str(a) for a in adaylar if a.is_file()), None)
    if not bash:
        pytest.skip("bash yok")
    assert b"\r\n" not in (KOK / "packaging" / betik).read_bytes()
    r = subprocess.run([bash, "-n", f"packaging/{betik}"], cwd=KOK, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --------------------------------------------------------------------------- sürüm kilidi
ISTISNA = {"cryptography": "48.0.1", "opencv-python-headless": "4.12.0.88", "pymupdf-fonts": "1.0.5",
           "macholib": "1.16.3"}


def _kilit() -> dict[str, str]:
    from packaging.utils import canonicalize_name

    return {canonicalize_name(a): s for a, s in (x.split("==") for x in _betik("mac_tekerler").satirlar())}


def test_kilit_windows_ortamiyla_ayni_istisnalar_acik():
    kilit = _kilit()
    assert {a: kilit[a] for a in ISTISNA} == ISTISNA
    assert "pywin32" not in kilit
    for ad, surum in kilit.items():
        if ad in ISTISNA:
            continue
        assert metadata.version(ad) == surum, ad


def test_kilit_butun_mac_bagimliliklarini_icerir():
    """requirements.txt + PyInstaller'ın Mac işaretleriyle bağımlılık kapanışı kilitte olmalı."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    kilit = _kilit()
    ortam = {"sys_platform": "darwin", "platform_system": "Darwin", "os_name": "posix",
             "platform_machine": "x86_64", "platform_python_implementation": "CPython"}
    satirlar = (s.split("#")[0].strip() for s in _oku("requirements.txt").splitlines())
    kuyruk = [(Requirement(s), "") for s in satirlar if s] + [(Requirement("pyinstaller"), "")]
    gorulen = set()
    while kuyruk:
        istek, ek = kuyruk.pop()
        if istek.marker and not istek.marker.evaluate({**ortam, "extra": ek}):
            continue
        ad = canonicalize_name(istek.name)
        assert ad in kilit, f"{ad} packaging/mac_kilit.txt içinde yok"
        if (ad, tuple(istek.extras)) in gorulen:
            continue
        gorulen.add((ad, tuple(istek.extras)))
        try:
            alt = metadata.requires(ad) or []
        except metadata.PackageNotFoundError:
            continue
        kuyruk += [(Requirement(q), e) for q in alt for e in ("", *istek.extras)]


def test_teker_indirme_saf_olmayan_kaynaktan_yapmaz(tmp_path):
    mt = _betik("mac_tekerler")

    def pip(ad):
        def calis(*arg):
            if arg[0] == "download":
                assert "macosx_13_0_x86_64" in arg and "--only-binary=:all:" in arg
                return False
            (tmp_path / ad).write_bytes(b"x")
            return True
        return calis

    mt.getir("a==1", tmp_path, "x86_64", pip=pip("a-1-py3-none-any.whl"))
    with pytest.raises(SystemExit):
        mt.getir("b==1", tmp_path, "x86_64", pip=pip("b-1-cp312-cp312-macosx_15_0_x86_64.whl"))


def test_tekerler_birlikte_iner_inmeyen_kaynaktan_yapilir(tmp_path):
    mt = _betik("mac_tekerler")
    istenen = [f"p{i}==1" for i in range(12)]
    cagrilar = []

    def pip(*arg):
        cagrilar.append((arg[0], arg[-1]))
        if arg[0] == "download" and arg[-1] == "p7==1":      # hazır tekeri yok
            return False
        (tmp_path / f"{arg[-1][:-3]}-1-py3-none-any.whl").write_bytes(b"x")
        return True

    mt.hepsini_getir(istenen, tmp_path, "arm64", pip=pip)
    assert {y.name for y in tmp_path.glob("*.whl")} == {f"p{i}-1-py3-none-any.whl" for i in range(12)}
    assert [c for c in cagrilar if c[0] == "wheel"] == [("wheel", "p7==1")]
    assert {g for tur, g in cagrilar if tur == "download"} == set(istenen)


# --------------------------------------------------------------------------- birleştirme
INCE = b"\xcf\xfa\xed\xfe"


class SahteLipo:
    def mimariler(self, yol):
        return yol.read_bytes()[4:].decode().split(":")[0].split("+")

    def ince(self, yol, mimari, hedef):
        hedef.write_bytes(INCE + mimari.encode())

    def birlestir(self, parcalar, hedef):
        hedef.write_bytes(INCE + "+".join(m for p in parcalar for m in self.mimariler(p)).encode())


def _paket(kok: Path, dosyalar: dict[str, bytes]) -> Path:
    for ad, veri in dosyalar.items():
        yol = kok / ad
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_bytes(veri)
    return kok


def test_deneme_kopyasi_surumu_09_yapar_degismezse_durur():
    akis = _oku(".github", "workflows", "mac.yml")
    assert "[deneme]" in akis.split("on:")[0]
    assert """sed -i '' 's/^APP_VERSION = "[^"]*"/APP_VERSION = "0.9"/' src/version.py""" in akis
    assert """grep -q '^APP_VERSION = "0.9"' src/version.py""" in akis
    satirlar = [s for s in _oku("src", "version.py").splitlines() if s.startswith('APP_VERSION = "')]
    assert len(satirlar) == 1                  # sed'in eşleşeceği satır


def test_birlestirme_karar_mantigi(tmp_path):
    mb = _betik("mac_birlestir")
    ortak = {"Contents/Info.plist": b"ayni"}
    arm = _paket(tmp_path / "a", {**ortak, "Contents/MacOS/EKLE": INCE + b"arm64:1",
                                  "Contents/Frameworks/yalniz_arm.dylib": INCE + b"arm64",
                                  "Contents/Frameworks/x.dist-info/RECORD": b"1"})
    intel = _paket(tmp_path / "b", {**ortak, "Contents/MacOS/EKLE": INCE + b"x86_64:2",
                                    "Contents/Frameworks/yalniz_intel.dylib": INCE + b"x86_64",
                                    "Contents/Frameworks/x.dist-info/RECORD": b"2"})
    rapor = mb.birlestir(arm, intel, tmp_path / "c", lipo=SahteLipo())
    assert rapor["lipo"] == ["Contents/MacOS/EKLE"]
    assert (tmp_path / "c" / "Contents/MacOS/EKLE").read_bytes() == INCE + b"arm64+x86_64"
    assert len(rapor["tek_yan"]) == 2 and rapor["beklenen_fark"] == ["Contents/Frameworks/x.dist-info/RECORD"]
    assert (tmp_path / "c" / "Contents/Frameworks/x.dist-info/RECORD").read_bytes() == b"1"


@pytest.mark.parametrize("ad", ["Contents/Resources/a.py", "Contents/Resources/b.json", "Contents/Info.plist"])
def test_birlestirme_beklenmeyen_fark_uyarir_kati_kipte_durur(tmp_path, capsys, ad):
    mb = _betik("mac_birlestir")
    arm, intel = _paket(tmp_path / "a", {ad: b"1"}), _paket(tmp_path / "b", {ad: b"2"})
    rapor = mb.birlestir(arm, intel, tmp_path / "c", lipo=SahteLipo(), kati=False)
    assert rapor["uyari"] == [ad] and (tmp_path / "c" / ad).read_bytes() == b"1"
    assert "UYARI: beklenmeyen fark" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="beklenmeyen"):
        mb.birlestir(arm, intel, tmp_path / "d", lipo=SahteLipo(), kati=True)


def test_birlestirme_mach_o_uyusmazligi_ve_eksik_dilim_durdurur(tmp_path):
    mb = _betik("mac_birlestir")
    with pytest.raises(SystemExit, match="Mach-O"):
        mb.birlestir(_paket(tmp_path / "a", {"x": INCE + b"arm64"}), _paket(tmp_path / "b", {"x": b"metin"}),
                     tmp_path / "c", lipo=SahteLipo(), kati=False)
    with pytest.raises(SystemExit, match="dilimi yok"):
        mb.birlestir(_paket(tmp_path / "e", {"x": INCE + b"arm64:1"}), _paket(tmp_path / "f", {"x": INCE + b"arm64:2"}),
                     tmp_path / "g", lipo=SahteLipo(), kati=False)


def test_birlestirme_simgesel_bagi_korur(tmp_path):
    mb = _betik("mac_birlestir")
    for ad in ("a", "b"):
        _paket(tmp_path / ad, {"Contents/Resources/veri.txt": b"1"})
        (tmp_path / ad / "Contents" / "Frameworks").mkdir()
        try:
            os.symlink("../Resources/veri.txt", tmp_path / ad / "Contents" / "Frameworks" / "veri.txt")
        except OSError:
            pytest.skip("simgesel bağ kurma izni yok")
    mb.birlestir(tmp_path / "a", tmp_path / "b", tmp_path / "c", lipo=SahteLipo())
    assert (tmp_path / "c" / "Contents" / "Frameworks" / "veri.txt").is_symlink()


def test_surum_denetimi(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(KOK / "packaging"))
    md = _betik("mac_denetle")
    eski = "      cmd LC_BUILD_VERSION\n  cmdsize 32\n platform 1\n    minos 11.0\n      sdk 15.0\n"
    cok_eski = "      cmd LC_VERSION_MIN_MACOSX\n  cmdsize 16\n  version 10.13\n      sdk 14.0\n"
    assert md.en_dusuk(eski) == (11, 0) and md.en_dusuk(cok_eski) == (10, 13) and md.en_dusuk("bos") is None
    app = _paket(tmp_path / "EKLE.app", {"Contents/MacOS/EKLE": INCE + b"arm64+x86_64",
                                         "Contents/Resources/bin/tesseract": INCE + b"arm64"})
    hatalar, tekler = md.denetle(app, ["arm64", "x86_64"], lipo=SahteLipo(),
                                 otool=lambda yol, m: eski.replace("11.0", "14.0") if m == "x86_64" else eski)
    assert len(tekler) == 1
    assert not md.qt_turkce_var(app)
    _paket(app, {"Contents/Resources/PyQt6/Qt6/translations/qtbase_tr.qm": b"x"})
    assert md.qt_turkce_var(app)
    assert "PyQt6/Qt6/translations" in _oku("packaging", "ekle_mac.spec")
    assert any("x86_64 dilimi yok" in h for h in hatalar) and any("macOS 14.0 istiyor" in h for h in hatalar)


@pytest.mark.parametrize("yol, gecici", [
    ("/Volumes/EKLE 1.1/EKLE.app/Contents/MacOS/EKLE", True),
    ("/private/var/folders/a/AppTranslocation/B/d/EKLE.app/Contents/MacOS/EKLE", True),
    ("/Applications/EKLE.app/Contents/MacOS/EKLE", False),
    ("/Volumes/Arsiv/Applications/EKLE.app/Contents/MacOS/EKLE", False),
])
def test_gecici_konumdan_baglanti_kurulmaz(tmp_path, monkeypatch, yol, gecici):
    from src.mcp_server import istemciler

    monkeypatch.setattr(plat, "_ZORLA", "mac")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", yol)
    assert yollar.gecici_uygulama_konumu(yol) is gecici
    (tmp_path / ".cursor").mkdir()
    ortam = {"HOME": str(tmp_path)}
    p = istemciler.plan("cursor", "kur", ortam)
    assert (p["sonuc"] == "tasinmali") is gecici
    c = istemciler.claude_code_plan("kur", which=lambda _a: "/usr/local/bin/claude")
    assert (c["sonuc"] == "tasinmali") is gecici
    if gecici:
        assert "Uygulamalar" in p["mesaj"]
        assert istemciler.uygula(p)["yazildi"] is False
        assert istemciler.claude_code_uygula(c, calistir=lambda *a, **k: pytest.fail("çalışmamalı"))["yazildi"] is False
        assert not (tmp_path / ".cursor" / "mcp.json").exists()
    assert istemciler.plan("cursor", "kaldir", ortam)["sonuc"] == "degisiklik_yok"     # kaldırma engellenmez


def test_claude_komutu_mac_te_path_disinda_bulunur(tmp_path, monkeypatch):
    from src.mcp_server import istemciler

    komut = tmp_path / ".local" / "bin" / "claude"
    komut.parent.mkdir(parents=True)
    komut.write_text("x", encoding="utf-8")
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    monkeypatch.setattr(yollar, "_ev", lambda: tmp_path)
    p = istemciler.claude_code_plan("kur", which=lambda _a: None)
    assert p["sonuc"] == "ekle" and p["yurutulebilir"] == str(komut)
    gorulen = {}

    def calistir(argv, **k):
        gorulen.update(argv=argv, **k)
        return type("S", (), {"returncode": 0})()

    assert istemciler.claude_code_uygula(p, calistir=calistir)["yazildi"] is True
    assert gorulen["argv"][0] == str(komut) and gorulen["env"]["PATH"].startswith(str(komut.parent) + os.pathsep)


def test_windows_claude_davranisi_ayni(monkeypatch):
    from src.mcp_server import istemciler

    monkeypatch.setattr(plat, "_ZORLA", "windows")
    assert yollar.claude_ikili_adaylari() == []
    assert istemciler.claude_code_plan("kur", which=lambda _a: None)["sonuc"] == "istemci_yok"


def test_libreoffice_ev_klasorunde_de_aranir(tmp_path, monkeypatch):
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    monkeypatch.setattr(yollar, "_ev", lambda: tmp_path)
    adaylar = yollar.libreoffice_adaylari()
    assert tmp_path / "Applications" / "LibreOffice.app" / "Contents" / "MacOS" / "soffice" in adaylar


def test_kullanim_rehberi_mac_adimi(monkeypatch):
    pytest.importorskip("PyQt6")
    from src.ui.dialogs import mcp_kullanim_dialog as mk

    monkeypatch.setattr(plat, "_ZORLA", "windows")
    assert mk.adimlar() == mk.ADIMLAR and "⌘Q" not in mk.baglandi_metni("Claude")
    monkeypatch.setattr(plat, "_ZORLA", "mac")
    assert "Yol Adı Olarak Kopyala" in mk.adimlar()[0][1] and "⌘Q" in mk.baglandi_metni("Claude")
    assert mk.adimlar()[1:] == mk.ADIMLAR[1:]
