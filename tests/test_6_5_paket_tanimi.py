"""Paket tanımı durağan denetimi.

Dosyalar METİN olarak okunur, çalıştırılmaz (PyInstaller/Inno Setup gerekmez).

  (a) `packaging/ekle.spec`: `EKLE-mcp` exe'si `console=True`, `EKLE` exe'si `console=False`,
      `COLLECT(` aynı klasöre `mcp_exe` alır.
  (b) `packaging/ekle_mcp_launcher.py`: `--mcp` ekler ve `src.main.main` çağırır.
  (c) `src/main.py`: istemci komutu denetimi `mcp_modu_isteniyor` denetiminden ÖNCE gelir ve
      `main` içinde `from PyQt6` satırlarından önce `return` eder.
  (d) `src/mcp_server/kayit.py:EXE_ADI == "EKLE-mcp.exe"`.
  (e) KOŞULLU: `packaging/ekle_setup.iss` içinde `[Types]` varsa kurulum seçenekleri denetlenir;
      yoksa atlanır.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
from pathlib import Path

import pytest

from src import updater, version
from src.mcp_server import kayit

PROJE_KOK = Path(__file__).resolve().parents[1]
SPEC = PROJE_KOK / "packaging" / "ekle.spec"
MCP_LAUNCHER = PROJE_KOK / "packaging" / "ekle_mcp_launcher.py"
ANA_KAYNAK = PROJE_KOK / "src" / "main.py"
ISS = PROJE_KOK / "packaging" / "ekle_setup.iss"


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def _metin(yol: Path) -> str:
    return yol.read_text(encoding="utf-8")


def _parantez_bloklari(metin: str, cagri: str) -> list[str]:
    """`cagri(` ile başlayan, parantezi dengeli blokların metinleri (ör. EXE( ... ))."""
    bloklar: list[str] = []
    for m in re.finditer(re.escape(cagri), metin):
        derinlik = 0
        for i in range(m.start(), len(metin)):
            if metin[i] == "(":
                derinlik += 1
            elif metin[i] == ")":
                derinlik -= 1
                if derinlik == 0:
                    bloklar.append(metin[m.start():i + 1])
                    break
    return bloklar


# --------------------------------------------------------------------------- #
# (a) ekle.spec
# --------------------------------------------------------------------------- #


def test_a_spec_mcp_exe_konsollu_ana_exe_konsolsuz() -> None:
    """`EKLE-mcp` exe'si console=True, `EKLE` exe'si console=False; COLLECT mcp_exe alır."""
    spec = _metin(SPEC)
    exe_bloklari = _parantez_bloklari(spec, "EXE(")
    assert len(exe_bloklari) == 2, f"iki EXE tanımı bekleniyordu, {len(exe_bloklari)} bulundu"

    mcp_blok = [b for b in exe_bloklari if 'name="EKLE-mcp"' in b]
    ana_blok = [b for b in exe_bloklari if re.search(r'name="EKLE"(?!-)', b)]
    assert len(mcp_blok) == 1, "EKLE-mcp EXE bloğu yok"
    assert len(ana_blok) == 1, "EKLE EXE bloğu yok"
    assert "console=True" in mcp_blok[0], "MCP exe'si konsollu değil (KUSUR-50)"
    assert "console=False" in ana_blok[0], "ana exe konsolsuz olmalı"

    collect = _parantez_bloklari(spec, "COLLECT(")
    assert len(collect) == 1
    assert "mcp_exe" in collect[0], "COLLECT mcp_exe'yi dışarıda bırakıyor"


# --------------------------------------------------------------------------- #
# (b) ekle_mcp_launcher.py
# --------------------------------------------------------------------------- #


def test_b_mcp_launcher_mcp_ekler_ve_main_cagirir() -> None:
    """Giriş noktası `--mcp` ekler ve `src.main.main` çağırır."""
    kaynak = _metin(MCP_LAUNCHER)
    assert '"--mcp"' in kaynak, "launcher `--mcp` eklemiyor"
    assert re.search(r"from\s+src\.main\s+import\s+main", kaynak), "src.main.main içe aktarılmıyor"
    assert re.search(r"\bmain\s*\(", kaynak), "main çağrılmıyor"


# --------------------------------------------------------------------------- #
# (c) src/main.py sırası
# --------------------------------------------------------------------------- #


def test_c_main_istemci_komutu_arayuzden_once() -> None:
    """`main` içinde istemci komutu denetimi `--mcp` denetiminden ve PyQt6 içe aktarmasından önce."""
    kaynak = _metin(ANA_KAYNAK)
    konum = kaynak.index("def main(")
    govde = kaynak[konum:]

    istemci = govde.index("istemci_komutu(argv)")
    donus = govde.index("return istemci_komutu_calistir(argv)")
    mcp = govde.index("mcp_modu_isteniyor(argv)")
    pyqt = govde.index("from PyQt6")

    assert istemci < mcp, "istemci komutu `--mcp` denetiminden sonra geliyor"
    assert donus < pyqt, "istemci komutu PyQt6 yüklenmeden dönmüyor"


# --------------------------------------------------------------------------- #
# (d) kayit.EXE_ADI
# --------------------------------------------------------------------------- #


def test_d_kayit_exe_adi() -> None:
    """Kayıt tanımı konsollu `EKLE-mcp.exe`'ye işaret eder."""
    assert kayit.EXE_ADI == "EKLE-mcp.exe"


# --------------------------------------------------------------------------- #
# (e) KOŞULLU — Inno Setup betiği
# --------------------------------------------------------------------------- #


def test_e_kurulum_betigi_istemci_secenekleri() -> None:
    """`[Types]` varsa 3 tür + kur/onar/kaldır komutları + kaldırmada mcp_onay temizliği."""
    iss = _metin(ISS)
    if "[Types]" not in iss:
        pytest.skip("S4 kurulum betiği henüz yok")

    tur_bolumu = iss.split("[Types]", 1)[1].split("[", 1)[0]
    tur_satirlari = [s for s in tur_bolumu.splitlines() if s.strip().startswith("Name:")
                     or re.match(r'\s*Name:\s*"', s)]
    assert len(tur_satirlari) == 3, f"[Types] altında 3 tür bekleniyordu: {tur_satirlari}"

    for gerekli in ("--mcp-istemci-kur", "--mcp-istemci-onar", "--mcp-istemci-kaldir hepsi"):
        assert gerekli in iss, f"kurulum betiğinde {gerekli} yok"

    assert "[UninstallDelete]" in iss, "kaldırma temizliği bölümü yok"
    kaldirma = iss.split("[UninstallDelete]", 1)[1]
    assert "mcp_onay" in kaldirma, "kaldırmada mcp_onay klasörü temizlenmiyor"


# --------------------------------------------------------------------------- #
# (f) İndirme başarısız olursa: anlaşılır uyarı, "yeniden dene", eksiksiz liste (23.12.2026 temiz Windows denemesi)
# --------------------------------------------------------------------------- #


def _iss_kod() -> str:
    return _metin(ISS).split("[Code]", 1)[1]


def _iss_yordam(ad: str) -> str:
    """Pascal yordamının gövdesi (başlığından bir sonraki sütun-0 ``end;``e kadar)."""
    kod = _iss_kod().replace("\r\n", "\n")
    bas = re.search(rf"^(?:procedure|function) {ad}\b", kod, re.M)
    assert bas, f"kurulum betiğinde {ad} yok"
    return kod[bas.start():kod.index("\nend;", bas.start())]


def test_f_teknik_hata_metni_ekrana_yazilmaz() -> None:
    """İngilizce iç hata (``GetExceptionMessage``) yalnız günlüğe yazılır, hiçbir pencerede gösterilmez."""
    for cagri in re.findall(r"MsgBox\((?:[^()]|\([^()]*\))*\)", _iss_kod()):
        assert "GetExceptionMessage" not in cagri, cagri[:160]
    assert "GetExceptionMessage" not in _iss_yordam("YenidenDenensin")
    assert "Yeniden dene" in _iss_yordam("YenidenDenensin")


def test_f_biri_inmezse_oburu_yine_denenir() -> None:
    """Her bileşen kendi hata yakalamasıyla iner: birinin hatası öbürünü atlatmaz."""
    assert "except" in _iss_yordam("BilesenIndir")
    adim = _iss_yordam("NextButtonClick")
    assert adim.count("BilesenIndir(") == 2 and "except" not in adim


def test_f_inmeyen_bilesen_eksik_listesine_girer() -> None:
    """Eksik listesi kurulum dosyasının inmiş olmasına bağlanmaz: inmeyen Ollama/Tesseract da yazılır."""
    adim = _iss_yordam("CurStepChanged")
    for oge, exe in (("ItemTesseract", "TesseractExe"), ("ItemOllama", "OllamaExe")):
        assert re.search(rf"^    if Wanted\({oge}\) and not FileExists\({exe}\) then\n\s+Eksik :=", adim, re.M), oge


def test_f_model_notu_yalniz_ollama_varsa() -> None:
    """Modelleri Ollama indirir; Ollama kurulmadıysa bitiş sayfası "indirilecek" demez."""
    assert "FileExists(OllamaExe)" in _iss_yordam("CurPageChanged")


# --------------------------------------------------------------------------- #
# (g) Sürüm numarası, program kimliği, lisans dosyaları, kaldırma temizliği, gereksiz parçalar (23.12.2026 yayın hazırlığı)
# --------------------------------------------------------------------------- #

TELIF = "© 2026 Enes Özhan. Lisans: GNU AGPL-3.0-or-later"


class _Yanit(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize("yayin, kurulu, yeni", [("1.0", "0.9", True), ("1.0", "1.0", False), ("1.1", "1.0", True)])
def test_g_guncelleyici_yeni_surumu_tanir(monkeypatch, yayin: str, kurulu: str, yeni: bool) -> None:
    veri = json.dumps({"version": yayin, "url": "https://ornek.invalid/x.exe", "sha256": "0" * 64}).encode()
    monkeypatch.setattr(updater, "_get", lambda url: _Yanit(veri))
    bilgi = updater.check_for_update("https://ornek.invalid/latest.json", current=kurulu)
    assert (bilgi is not None) is yeni


def test_g_surum_numarasi_yalniz_version_py_de() -> None:
    assert re.fullmatch(r"\d+\.\d+(\.\d+)?", version.APP_VERSION)
    assert not re.search(r"#define\s+AppVersion", _metin(ISS)), "kurulum betiğinde elle yazılmış sürüm var"
    assert version.APP_VERSION not in _metin(PROJE_KOK / "installer" / "SURUM_NOTU.txt")


def test_g_exe_ozellikleri_spec_icinde_surum_tek_yerden() -> None:
    spec = _metin(SPEC)
    exe_bloklari = _parantez_bloklari(spec, "EXE(")
    assert all("version=surum_bilgisi(" in b for b in exe_bloklari)
    for metin in ('"Enes Özhan"', TELIF, "EKLE - Dava eklerini hazırlama", "EKLE - Yapay zekâ uygulaması bağlantısı",
                  "041f04b0", "src\" / \"version.py"):
        assert metin in spec, metin
    assert not re.search(r"""["']\d+\.\d+(\.\d+)*["']""", spec), "sürüm spec içine elle yazılmış"


def test_g_kurulum_dosyasi_ozellikleri() -> None:
    ayar = _metin(ISS).split("[Setup]", 1)[1].split("[Languages]", 1)[0]
    for satir in ("VersionInfoVersion={#AppVersion}", "VersionInfoProductName={#AppName}",
                  "VersionInfoDescription={#AppName} Kurulumu", f"VersionInfoCopyright={TELIF}",
                  f"AppCopyright={TELIF}"):
        assert satir in ayar, satir
    assert "LicenseFile" not in ayar, "lisans kabul sayfası istenmiyor"
    assert ISS.read_bytes().startswith(b"\xef\xbb\xbf"), "BOM yoksa Inno Türkçe harfleri bozar"


def test_g_lisans_dosyalari_pakete_ve_kurulum_kokune() -> None:
    spec = _metin(SPEC)
    assert 'ROOT / "LICENSE"' in spec and 'ROOT / "UCUNCU_TARAF_LISANSLARI.txt"' in spec
    assert 'for d in LISANSLAR' in spec and "raise SystemExit" in spec
    iss = _metin(ISS)
    assert re.search(r'Source: "\.\.\\LICENSE"; DestDir: "\{app\}"; DestName: "LISANS\.txt"', iss)
    assert re.search(r'Source: "\.\.\\UCUNCU_TARAF_LISANSLARI\.txt"; DestDir: "\{app\}"', iss)


def _bolum(ad: str) -> list[str]:
    govde = _metin(ISS).split(f"\n[{ad}]", 1)[1]
    govde = re.split(r"\n\[[A-Za-z]+\]", govde, maxsplit=1)[0]
    return [s for s in govde.splitlines() if s.startswith("Type:")]


def test_g_kaldirma_gunluk_ve_olcum_dosyasini_siler() -> None:
    satirlar = _bolum("UninstallDelete")
    metin = "\n".join(satirlar)
    for ad in (r"logs\ekle.log*", "perf.json", "ayarlar.json", "mcp_onay"):
        assert ad in metin, ad
    # Klasörler yalnız boşsa silinir; kökü ya da logs'u topluca silen satır yok.
    for satir in satirlar:
        if "filesandordirs" in satir:
            assert r"\EKLE\mcp_onay" in satir, satir
    assert satirlar[-1] == 'Type: dirifempty; Name: "{localappdata}\\EKLE"'
    # Güncellemede (kaldırma çalışmaz) silme yapan bölüm yok.
    assert "[InstallDelete]" not in _metin(ISS)


def test_g_kaldirmada_yalniz_bu_kurulumun_mcp_sureci_kapatilir() -> None:
    yordam = _iss_yordam("SurecBul")
    assert "CompareText(Yol, Hedef) = 0" in yordam and "taskkill" not in yordam
    assert _iss_kod().count("Win32_Process") == 1, "süreç sorgusu tek yardımcıda olmalı"
    adim = _iss_yordam("CurUninstallStepChanged")
    assert "usUninstall" in adim and r"SurecBul(ExpandConstant('{app}\EKLE-mcp.exe'), True)" in adim


def test_g_kaldirmada_acik_pencere_sorulur_zorla_kapatilmaz() -> None:
    adim = _iss_yordam("InitializeUninstall")
    assert r"SurecBul(ExpandConstant('{app}\{#AppExe}'), False)" in adim
    assert "not UninstallSilent" in adim and "MB_RETRYCANCEL" in adim and "Result := False" in adim
    assert "EKLE şu anda açık." in adim and "Terminate" not in adim


def _gereksiz_kalibi() -> "re.Pattern[str]":
    parca = _parantez_bloklari(_metin(SPEC), "GEREKSIZ = re.compile(")[0]
    return eval(parca.split("=", 1)[1], {"re": re})  # noqa: S307 (depodaki kendi dosyamız)


@pytest.mark.parametrize("yol", [
    "cv2/opencv_videoio_ffmpeg500_64.dll", "PyQt6/Qt6/bin/opengl32sw.dll", "PyQt6/Qt6/bin/Qt6Pdf.dll",
    "PyQt6/Qt6/plugins/imageformats/qpdf.dll", "numpy/_core/_multiarray_tests.cp312-win_amd64.pyd",
    "PyQt6\\Qt6\\translations\\qtbase_de.qm", "PyQt6/Qt6/translations/qt_help_en.qm",
    "libssl-3-x64.dll", "libcrypto-3-x64.dll", "PyQt6/Qt6/plugins/tls/qopensslbackend.dll",
])
def test_g_gereksiz_parcalar_cikarilir(yol: str) -> None:
    assert _gereksiz_kalibi().search(yol.replace("\\", "/"))


@pytest.mark.parametrize("yol", [
    "cv2/cv2.pyd", "PyQt6/Qt6/translations/qtbase_tr.qm", "PyQt6/Qt6/translations/qt_tr.qm",
    "PyQt6/Qt6/plugins/imageformats/qsvg.dll", "PyQt6/Qt6/plugins/iconengines/qsvgicon.dll",
    "PyQt6/Qt6/bin/Qt6Svg.dll", "pywin32_system32/pythoncom312.dll", "pywin32_system32/pywintypes312.dll",
    "tessdata/tur.traineddata", "tessdata/osd.traineddata", "LICENSE",
    "libssl-3.dll", "libcrypto-3.dll", "_ssl.pyd", "PyQt6/Qt6/plugins/tls/qschannelbackend.dll",
])
def test_g_gerekli_parcalar_kalir(yol: str) -> None:
    assert not _gereksiz_kalibi().search(yol)


def test_g_surum_notu_kisa_ve_imzasiz_uyarisi_duruyor() -> None:
    satirlar = [s for s in _metin(PROJE_KOK / "installer" / "SURUM_NOTU.txt").splitlines() if s.strip()]
    assert len(satirlar) <= 8
    assert "imzasızdır" in satirlar[-1] and "Yine de çalıştır" in satirlar[-1]
    assert "—" not in "".join(satirlar)


# --------------------------------------------------------------------------- #
# (h) İndirilen Ollama ve Tesseract: sürüm ve SHA-256 sabit (23.12.2026)
# --------------------------------------------------------------------------- #


def _tanim(ad: str) -> str:
    return re.search(rf'^#define {ad} "([^"]+)"', _metin(ISS), re.M)[1]


def test_h_adresler_surume_sabit_ve_ozetli() -> None:
    assert "/releases/download/v0.40.18/" in _tanim("OllamaUrl")
    assert "/releases/download/v5.4.0.20240606/" in _tanim("TesseractUrl")
    assert _tanim("OllamaSha256") == "ad2bb47aa969b21cf8dd81b2d9f9a6d5030270ed242ef55087118c37c510acc2"
    assert _tanim("TesseractSha256") == "c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9"


def test_h_iki_ozet_iki_indirme_yoluna_gider() -> None:
    adim = _iss_yordam("NextButtonClick")
    for ad in ("Ollama", "Tesseract"):
        assert f"'{{#{ad}Url}}', '{ad}Setup.exe', '{ad}', '{{#{ad}Sha256}}'" in adim, ad
    indir = _iss_yordam("BilesenIndir")
    assert "ParalelIndir(Url, HedefAd, Etiket, Ozet)" in indir           # çok bağlantılı yol
    assert "DownloadPage.Add(Url, HedefAd, Ozet);" in indir              # tek bağlantılı yedek yol
    assert "DeleteFile(" in indir
    assert """-Digest ' + Ozet""" in _iss_yordam("ParalelIndir")
    betik = _metin(PROJE_KOK / "packaging" / "paralel_indir.ps1")
    assert "$beklenen = $Digest" in betik and "throw 'ozet-uyusmuyor'" in betik


def test_i_pytest_iki_exe_de_de_disarida() -> None:
    spec = _metin(SPEC)
    assert re.search(r'^HARIC = \[[^\]]*"pytest", "_pytest"', spec, re.M)
    assert spec.count("excludes=HARIC,") == 2


@pytest.mark.windows_only     # denetlenen derleme tanımı Windows paketinin
def test_i_yabanci_ikili_derlemeyi_durdurur() -> None:
    spec = _metin(SPEC)
    for ad in ("a", "mcp_a"):
        assert re.search(rf"^yabanci_denetle\({ad}\.binaries\)$", spec, re.M), ad
    govde = spec[spec.index("IZINLI_KOKLER = "):spec.index("a = Analysis(")]
    ortam = {"os": os, "sys": sys, "ROOT": PROJE_KOK}
    exec(govde, ortam)  # noqa: S102 (depodaki kendi dosyamız)
    ortam["yabanci_denetle"]([("x.pyd", str(PROJE_KOK / "src" / "x.pyd"), "EXTENSION"),
                              ("python3.dll", os.path.join(sys.base_prefix, "python3.dll"), "BINARY")])
    with pytest.raises(SystemExit, match="libssl"):
        ortam["yabanci_denetle"]([("libssl-3-x64.dll", "C:/Program Files/Git/ucrt64/bin/libssl-3-x64.dll", "BINARY")])

