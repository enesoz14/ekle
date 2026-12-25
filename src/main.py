"""EKLE uygulama giriş noktası: ``.venv\\Scripts\\python.exe -m src.main``."""

from __future__ import annotations

import json
import logging
import sys

# Kurulum betiği/kaldırıcı bu seçeneklerle `EKLE.exe`yi çağırır; arayüz AÇILMAZ.
ISTEMCI_SECENEKLERI = ("--mcp-istemci-listele", "--mcp-istemci-kur",
                       "--mcp-istemci-kaldir", "--mcp-istemci-onar")


def kullanici_hatasi(exc_type, exc, tb) -> None:
    """Yakalanmamış istisnayı kullanıcı dostu kutuda gösterir (D1/KUSUR-1).

    Kutu açılamazsa (arayüz yok/bozuk) istisna günlüğe yazılır; süreç düşürülmez.
    """
    gunluk = logging.getLogger("ekle")
    gunluk.error("Yakalanmamış istisna", exc_info=(exc_type, exc, tb))
    ad = getattr(exc_type, "__name__", "Hata")
    mesaj = ("Beklenmeyen bir hata oluştu; işlem tamamlanmadı.\n\n"
             f"{ad}: {exc}\n\nAyrıntılar günlük dosyasında yer alır.")
    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox

        if QApplication.instance() is None:   # arayüz yok: kutu açmak anlamsız
            return
        QMessageBox.critical(None, "EKLE — Beklenmeyen Hata", mesaj)
    except Exception:  # noqa: BLE001 — kutu açılamazsa günlük yeter, uygulama düşmez
        gunluk.warning("Hata kutusu gösterilemedi", exc_info=True)


def kur_excepthook() -> None:
    """Yakalanmamış istisnaları kullanıcıya gösteren kancayı kurar (D1/KUSUR-1)."""
    sys.excepthook = kullanici_hatasi


def mcp_modu_isteniyor(argv: list[str] | None = None) -> bool:
    """Komut satırında `--mcp` var mı (MCP stdio çalışma modu; arayüz açılmaz)?"""
    return "--mcp" in (sys.argv[1:] if argv is None else list(argv))


def mcp_baslat(argv: list[str] | None = None) -> int:
    """MCP sunucusunu stdio ile çalıştırır (`EKLE.exe --mcp`); PyQt6 yüklenmez."""
    from src.mcp_server.server import calistir

    kalan = [a for a in (sys.argv[1:] if argv is None else list(argv)) if a != "--mcp"]
    return calistir(kalan)


def istemci_komutu(argv: list[str] | None = None) -> str | None:
    """Komut satırındaki yapay zekâ uygulaması kayıt seçeneği (yoksa None)."""
    argumanlar = sys.argv[1:] if argv is None else list(argv)
    for secenek in ISTEMCI_SECENEKLERI:
        if secenek in argumanlar:
            return secenek
    return None


def _secenek_degeri(argv: list[str], secenek: str) -> str | None:
    """Seçeneğin ardındaki değer (virgüllü liste); yoksa None."""
    if secenek not in argv:
        return None
    konum = argv.index(secenek) + 1
    if konum >= len(argv) or argv[konum].startswith("--"):
        return None
    return argv[konum]


def _kimlikler(metin: str, eylem: str, ortam) -> list:
    """`hepsi` genişletmesi: kur → algılanan kurulu istemciler, kaldir → tüm tanımlar."""
    from src.mcp_server import istemciler

    parcalar = [k.strip() for k in metin.split(",") if k.strip()]
    if parcalar == ["hepsi"]:
        if eylem == "kur":
            return [d["kimlik"] for d in istemciler.algila(ortam) if d["kurulu"]]
        return [t.kimlik for t in istemciler.ISTEMCILER]
    return parcalar


def _istemci_uygula(eylem: str, kimlikler: list, ortam) -> tuple:
    """Her kimliğe kur/kaldir uygular; (sonuçlar, denenen, başarılı) döndürür."""
    from src.mcp_server import istemciler

    islev = istemciler.kur if eylem == "kur" else istemciler.kaldir
    sonuc = []
    basarili = 0
    for kimlik in kimlikler:
        uygulandi = islev(kimlik, ortam)
        yazildi = bool(uygulandi.get("yazildi"))
        # "Değişiklik gerekmiyor" da başarıdır (istenen durum zaten sağlanmış).
        degisiklik_yok = (not yazildi
                          and istemciler.plan(kimlik, eylem, ortam).get("sonuc") == "degisiklik_yok")
        if yazildi or degisiklik_yok:
            basarili += 1
        sonuc.append({"istemci": kimlik, "yazildi": yazildi,
                      "mesaj": uygulandi.get("mesaj", "")})
    return sonuc, len(kimlikler), basarili


def istemci_komutu_calistir(argv: list[str] | None = None, ortam=None) -> int:
    """Kurulum komut satırını çalıştırır (arayüz/PyQt6 yüklenmez). Dönüş: çıkış kodu."""
    from src.mcp_server import istemciler

    argumanlar = sys.argv[1:] if argv is None else list(argv)
    komut = istemci_komutu(argumanlar)
    gunluk = logging.getLogger("ekle")
    if komut is None:
        return 0
    if komut == "--mcp-istemci-listele":
        print(json.dumps(istemciler.algila(ortam), ensure_ascii=False))
        return 0
    if komut == "--mcp-istemci-onar":
        sonuc = istemciler.onar(ortam)
        print(json.dumps(sonuc, ensure_ascii=False))
        for kayit_ in sonuc:
            gunluk.info("EKLE kaydı onarıldı: %s (yazıldı=%s) — %s",
                        kayit_.get("istemci"), kayit_.get("yazildi"), kayit_.get("mesaj"))
        return 0

    metin = _secenek_degeri(argumanlar, komut)
    if not metin:
        print(f"Eksik değer: {komut} için yapay zekâ uygulaması kimliği gerekli "
              "(örn. claude_desktop veya hepsi).")
        return 2
    eylem = "kur" if komut == "--mcp-istemci-kur" else "kaldir"
    kimlikler = _kimlikler(metin, eylem, ortam)
    bilinen = {t.kimlik for t in istemciler.ISTEMCILER}
    bilinmeyen = [k for k in kimlikler if k not in bilinen]
    if bilinmeyen:
        print("Bilinmeyen yapay zekâ uygulaması: " + ", ".join(bilinmeyen))
        return 2

    sonuc, denenen, basarili = _istemci_uygula(eylem, kimlikler, ortam)
    print(json.dumps(sonuc, ensure_ascii=False))
    for kayit_ in sonuc:
        gunluk.info("EKLE kaydı %s: %s (yazıldı=%s) — %s", eylem,
                    kayit_.get("istemci"), kayit_.get("yazildi"), kayit_.get("mesaj"))
    if denenen and not basarili:
        return 1
    return 0


# Kurulum sihirbazı, kullanıcının yapay zekâ modeli tercihini bu seçenekle bildirir; arayüz AÇILMAZ.
YZ_MODEL_TERCIHI_SECENEGI = "--yz-model-tercihi"
YZ_MODEL_TERCIHLERI = ("kucuk", "buyuk")


def yz_model_tercihi_isteniyor(argv: list[str] | None = None) -> bool:
    """Komut satırında `--yz-model-tercihi` var mı (yalnız ayar yazılır; arayüz açılmaz)?"""
    return YZ_MODEL_TERCIHI_SECENEGI in (sys.argv[1:] if argv is None else list(argv))


def yz_model_tercihi_calistir(argv: list[str] | None = None) -> int:
    """`--yz-model-tercihi kucuk|buyuk` → ayarlar `yz_buyuk_model`. Dönüş: 0 yazıldı, 2 geçersiz/eksik değer,
    1 ayar dosyası yazılamadı. PyQt6 yüklenmez, ağ çağrısı yapılmaz."""
    from src import ayarlar

    argumanlar = sys.argv[1:] if argv is None else list(argv)
    deger = (_secenek_degeri(argumanlar, YZ_MODEL_TERCIHI_SECENEGI) or "").strip().lower()
    if deger not in YZ_MODEL_TERCIHLERI:
        print(f"Eksik/geçersiz değer: {YZ_MODEL_TERCIHI_SECENEGI} için kucuk veya buyuk gerekli.")
        return 2
    try:
        ayarlar.yaz("yz_buyuk_model", deger == "buyuk")
    except OSError as hata:
        print(f"Ayar yazılamadı: {hata}")
        return 1
    logging.getLogger("ekle").info("Yapay zekâ model tercihi kaydedildi: %s", deger)
    return 0


# Mac: Ollama'yı arayüz açmadan indirip kurar ("İndir ve kur" düğmesinin yaptığı iş). Derleme denemesi kullanır.
OLLAMA_KUR_SECENEGI = "--ollama-kur"


def ollama_kur_calistir() -> int:
    """Kurar, sunucuyu başlatır. Dönüş: 0 sunucu yanıt veriyor, 1 kurulamadı/yanıt yok, 2 Mac değil."""
    from src import plat

    if not plat.mac_mu():
        print("Bu seçenek yalnız Mac'te çalışır.")
        return 2
    from src.ai_local import model_indirici, ollama_kurucu

    try:
        yol = ollama_kurucu.mac_kur()
    except Exception as hata:  # noqa: BLE001
        print(f"Ollama kurulamadı: {type(hata).__name__}: {hata}")
        return 1
    print(f"Ollama kuruldu: {yol}")
    if not model_indirici.sunucuyu_hazirla():
        print("Ollama sunucusu yanıt vermedi.")
        return 1
    print("Ollama sunucusu yanıt veriyor.")
    return 0


# MCP aracı `onay_penceresini_ac` bu seçenekle `EKLE.exe`yi çağırır; YALNIZ onay penceresi açılır.
ONAY_PENCERESI_SECENEGI = "--mcp-onay-penceresi"


def onay_penceresi_isteniyor(argv: list[str] | None = None) -> bool:
    """Komut satırında `--mcp-onay-penceresi` var mı (ana pencere açılmaz)?"""
    return ONAY_PENCERESI_SECENEGI in (sys.argv[1:] if argv is None else list(argv))


def onay_penceresi_argumanlari(argv: list[str]) -> tuple[str, str, str, int] | None:
    """`--kimlik <16 hane> --surum <12 hane> --ozet "<ad> · N belge"` → (kimlik, sürüm, ad, belge sayısı).

    Biçim hatalıysa None: pencere açılmaz, hiçbir şey yazılmaz (kimlik/sürüm yalnız hex).
    """
    import re

    kimlik = _secenek_degeri(argv, "--kimlik") or ""
    surum = _secenek_degeri(argv, "--surum") or ""
    ozet = _secenek_degeri(argv, "--ozet") or ""
    if not re.fullmatch(r"[0-9a-f]{16}", kimlik) or not re.fullmatch(r"[0-9a-f]{12}", surum):
        return None
    ad, ayrac, sayi = ozet.rpartition(" · ")
    belge_sayisi = 0
    if ayrac:
        ilk = sayi.split(" ")[0]
        belge_sayisi = int(ilk) if ilk.isdigit() else 0
    else:
        ad = ozet
    return kimlik, surum, ad[:200], belge_sayisi


def onay_penceresi_calistir(argv: list[str] | None = None, dialog_sinifi=None) -> int:
    """Yalnız MCP onay penceresini gösterir (ana pencere/dava indekslemesi yok).

    Onayı bu masaüstü süreci, kullanıcının kutuyu işaretleyip düğmeye basmasıyla yazar;
    MCP süreci onay VERMEZ. Dönüş: 0 işlem tamam/kapatıldı, 2 hatalı argüman, 1 kayıt yazılamadı.
    """
    argumanlar = sys.argv[1:] if argv is None else list(argv)
    ayrilmis = onay_penceresi_argumanlari(argumanlar)
    if ayrilmis is None:
        print("Eksik/hatalı değer: --kimlik (16 hane), --surum (12 hane) ve --ozet gerekli.")
        return 2
    kimlik, surum, ad, belge_sayisi = ayrilmis
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFont, QIcon
    from PyQt6.QtWidgets import QApplication, QMessageBox

    from src.mcp_server import onay
    from src.plat import sistem as _plat_sistem, yazi as _plat_yazi
    from src.ui import style
    from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog

    _plat_sistem.uygulama_kimligi_ayarla("EKLE.DavaEki.App")
    app = QApplication.instance() or QApplication(["EKLE"])
    app.setApplicationName("EKLE")
    turkce_arayuz(app)
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    aile, boyut = _plat_yazi.arayuz_yazi_tipi()
    if aile:
        app.setFont(QFont(aile, boyut))
    if style.ICON_ICO.exists():
        app.setWindowIcon(QIcon(str(style.ICON_ICO)))
    dlg = (dialog_sinifi or McpOnayDialog)(onay.durum(kimlik, surum), ad, belge_sayisi, None)
    from src import plat

    if plat.mac_mu():   # alt süreç penceresi Mac'te yapay zekâ uygulamasının arkasında açılabilir
        from PyQt6.QtCore import QTimer

        QTimer.singleShot(0, lambda: (dlg.raise_(), dlg.activateWindow()))
    dlg.exec()
    if dlg.secim == "onayla":
        try:
            onay.onay_ver(kimlik, surum)
        except (OSError, ValueError) as hata:
            QMessageBox.warning(None, "MCP veri onayı", str(hata))
            return 1
    elif dlg.secim == "geri_cek":
        onay.onay_kaldir(kimlik=kimlik)
    return 0


# Kurulum sihirbazı, bağlantı kurduysa bitişte bu seçenekle çağırır; YALNIZ kullanım rehberi açılır.
KULLANIM_REHBERI_SECENEGI = "--mcp-kullanim-rehberi"


def kullanim_rehberi_isteniyor(argv: list[str] | None = None) -> bool:
    """Komut satırında `--mcp-kullanim-rehberi` var mı (ana pencere açılmaz)?"""
    return KULLANIM_REHBERI_SECENEGI in (sys.argv[1:] if argv is None else list(argv))


def kullanim_rehberi_calistir(argv: list[str] | None = None, dialog_sinifi=None) -> int:
    """`--mcp-kullanim-rehberi [kimlik,kimlik]` → yalnız rehber penceresi; hiçbir şey yazılmaz.

    Tanınmayan kimlikler yok sayılır (ekrana komut satırından serbest metin yazılmaz).
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFont, QIcon
    from PyQt6.QtWidgets import QApplication

    from src.mcp_server import istemciler
    from src.plat import sistem as _plat_sistem, yazi as _plat_yazi
    from src.ui import style
    from src.ui.dialogs.mcp_kullanim_dialog import McpKullanimDialog

    argumanlar = sys.argv[1:] if argv is None else list(argv)
    istenen = (_secenek_degeri(argumanlar, KULLANIM_REHBERI_SECENEGI) or "").split(",")
    adlar = ", ".join(t.ad for t in istemciler.ISTEMCILER if t.kimlik in istenen)
    _plat_sistem.uygulama_kimligi_ayarla("EKLE.DavaEki.App")
    app = QApplication.instance() or QApplication(["EKLE"])
    app.setApplicationName("EKLE")
    turkce_arayuz(app)
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    aile, boyut = _plat_yazi.arayuz_yazi_tipi()
    if aile:
        app.setFont(QFont(aile, boyut))
    if style.ICON_ICO.exists():
        app.setWindowIcon(QIcon(str(style.ICON_ICO)))
    dlg = (dialog_sinifi or McpKullanimDialog)(None, adlar)
    dlg.setStyleSheet(style.QSS)
    dlg.exec()
    return 0


def turkce_arayuz(app) -> None:
    """Qt'nin kendi yazıları (Tamam, Evet, Hayır, sağ tık menüsündeki Kopyala, Yapıştır) Türkçe görünür.

    Çeviri dosyası bulunamazsa yazılar İngilizce kalır; açılış bundan etkilenmez.
    """
    from PyQt6.QtCore import QLibraryInfo, QTranslator

    cevirmen = QTranslator(app)
    if cevirmen.load("qtbase_tr", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(cevirmen)
    else:
        logging.getLogger("ekle").warning("Qt'nin Türkçe çevirisi yüklenemedi")


def _one_getir(pencere_tutucu: list) -> None:
    """Çalışan EKLE penceresini (simge durumundaysa da) öne getirir; pencere henüz kurulmadıysa bir şey yapmaz."""
    if not pencere_tutucu:
        return
    from PyQt6.QtCore import Qt

    win = pencere_tutucu[0]
    durum = win.windowState() & ~Qt.WindowState.WindowMinimized
    win.setWindowState(durum | Qt.WindowState.WindowActive)
    win.show()
    win.raise_()
    win.activateWindow()


def main(argv: list[str] | None = None) -> int:
    from src.logging_setup import setup_file_logging, stderr_isleyicisi

    logging.basicConfig(level=logging.INFO, handlers=[stderr_isleyicisi()])
    log_file = setup_file_logging()
    if istemci_komutu(argv) is not None:   # kurulum komut satırı: arayüz açılmaz
        return istemci_komutu_calistir(argv)
    if yz_model_tercihi_isteniyor(argv):   # kurulum sihirbazı: yalnız model tercihi yazılır
        return yz_model_tercihi_calistir(argv)
    if OLLAMA_KUR_SECENEGI in (sys.argv[1:] if argv is None else argv):
        return ollama_kur_calistir()
    if onay_penceresi_isteniyor(argv):   # MCP onay penceresi: yalnız bu pencere
        return onay_penceresi_calistir(argv)
    if kullanim_rehberi_isteniyor(argv):   # kurulum bitişi: yalnız yapay zekâ kullanım rehberi
        return kullanim_rehberi_calistir(argv)
    if mcp_modu_isteniyor(argv):   # MCP modu: arayüz açılmadan stdio sunucusu başlar
        logging.getLogger("ekle").info("MCP modu seçildi — arayüz açılmıyor")
        return mcp_baslat(argv)
    # Tek örnek: EKLE zaten açıksa yeni pencere açılmaz, çalışan pencere öne gelir (18.11: iki süreç aynı anda model
    # indiriyordu). Kilit, ağır içe aktarmalardan ÖNCE alınır: hızlı çift tıklamada iki süreç de yarışmasın (24.11).
    from src import tek_ornek

    birincil = tek_ornek.birincil_mi() if tek_ornek.etkin() else True
    logging.getLogger("ekle.ui").info("EKLE başlatıldı — günlük dosyası: %s", log_file)
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication

    from src.plat import sistem as _plat_sistem, yazi as _plat_yazi

    # Görev çubuğunda Python simgesi yerine EKLE simgesi görünsün (yalnız Windows; Mac'te Info.plist).
    _plat_sistem.uygulama_kimligi_ayarla("EKLE.DavaEki.App")
    from PyQt6.QtGui import QIcon

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("EKLE")
    turkce_arayuz(app)
    if not birincil:
        # Çalışan örnek açılışta olabilir (sunucusu henüz dinlemiyor): bekleyerek haber verilir; hiç yanıt gelmezse
        # (takılmış/ölmüş örnek) bu süreç birincil olur.
        if tek_ornek.birincil_ornege_bildir():
            logging.getLogger("ekle").info("EKLE zaten açık — çalışan pencere öne getirildi, bu süreç kapanıyor")
            return 0
        birincil = tek_ornek.birincil_mi()
    pencere_tutucu: list = []              # ana pencere kurulana kadar gelen istekler yalnız "tamam" yanıtlanır
    tek_sunucu = None
    if birincil and tek_ornek.etkin():
        tek_sunucu = tek_ornek.TekOrnekSunucusu(lambda: _one_getir(pencere_tutucu))
        tek_sunucu.baslat()
    from src.ui.main_window import MainWindow
    from src.ui import style

    kur_excepthook()   # D1/KUSUR-1: yakalanmamış istisna kutuda gösterilsin, süreç düşmesin
    # Windows koyu temadayken Qt başlık çubuğunu siyah çiziyor; uygulama açık temalıdır.
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    aile, boyut = _plat_yazi.arayuz_yazi_tipi()     # Windows: ("Segoe UI", 9) AYNEN; Mac: sistem yazı tipi
    if aile:
        app.setFont(QFont(aile, boyut))
    else:
        yazi_tipi = app.font()
        yazi_tipi.setPointSize(boyut)
        app.setFont(yazi_tipi)
    if style.ICON_ICO.exists():
        app.setWindowIcon(QIcon(str(style.ICON_ICO)))
    win = MainWindow()
    pencere_tutucu.append(win)
    win.ctl.background_refine = True   # yapay zekâ, boş kalan ekler için arka planda aranır (sonuç beklenmez)
    win.showMaximized()   # ekran ölçeğinden (%100/%125/%150…) bağımsız, kullanılabilir alanı tam kaplar
    # İlk açılış rehberi: pencere yerleştikten sonra (tamamlandıysa açılmaz; hata açılışı kesmez).
    from PyQt6.QtCore import QTimer

    def _rehber() -> None:
        try:
            win.acilis_akisi()             # yapay zekâ bileşenleri eksikse indirir; ardından ilk açılış rehberi
        except Exception:                  # noqa: BLE001
            logging.getLogger("ekle").warning("Açılış akışı başlatılamadı", exc_info=True)
            try:
                win.rehberi_baslat()
            except Exception:              # noqa: BLE001
                logging.getLogger("ekle").warning("Rehber başlatılamadı", exc_info=True)

    QTimer.singleShot(400, _rehber)
    # SIRA5D D5: "Adresle bağlantı" ayarı açıksa yerel sunucu burada başlar; hata uygulamayı düşürmez.
    try:
        win.http_sunucusunu_baslat()
    except Exception:                      # noqa: BLE001 — açılış hiçbir koşulda kesilmemeli
        logging.getLogger("ekle").warning("Adresle bağlantı sunucusu başlatılamadı", exc_info=True)
    from src.ui.update_flow import UpdateFlow

    updates = UpdateFlow(win)
    updates.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
