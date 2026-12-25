"""Gerçek ekranda arayüz görüntüleri: Mac'i olmadan görünümü denetlemek için (derleme artefaktı).

Kullanım: python packaging/mac_ekran.py <çıktı klasörü>
Kaynaktan çalışır (offscreen DEĞİL). `test_data` örnek davası analiz edilir; ana pencere (1440×815 ve
1280×720), ilk açılış kılavuzu ve Hakkında penceresi PNG olarak yazılır. Kullanıcı ayarlarına dokunmaz.
Süre sınırı aşılırsa süreç kendini kapatır; derlemeyi düşürmemek çağıranın işidir.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
SURE_SINIRI = 240      # saniye
BOYUTLAR = ((1440, 815), (1280, 720))


def _sure_doldu() -> None:
    print("Ekran görüntüsü süresi doldu", flush=True)
    os._exit(3)


def main(hedef: Path) -> int:
    hedef.mkdir(parents=True, exist_ok=True)
    gecici = Path(tempfile.mkdtemp(prefix="ekle_ekran_"))
    os.environ["EKLE_AYAR_KLASORU"] = str(gecici / "ayar")
    os.environ["EKLE_MCP_ONAY_KLASORU"] = str(gecici / "onay")
    sys.path.insert(0, str(KOK))
    shutil.copy2(KOK / "test_data" / "dilekce_ornek.docx", gecici / "dilekce_ornek.docx")
    shutil.copytree(KOK / "test_data" / "client_folder", gecici / "client_folder")

    from PyQt6.QtCore import QEventLoop, QSettings, Qt, QTimer
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication

    from src.main import turkce_arayuz

    app = QApplication(["EKLE"])
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    turkce_arayuz(app)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(gecici / "qsettings"))

    from src.plat import yazi
    from src.ui import style
    from src.ui.controller import EkleController
    from src.ui.dialogs.hakkinda_dialog import HakkindaDialog
    from src.ui.main_window import MainWindow

    aile, boyut = yazi.arayuz_yazi_tipi()
    if aile:
        app.setFont(QFont(aile, boyut))

    def bekle(ms: int = 800) -> None:
        dongu = QEventLoop()
        QTimer.singleShot(ms, dongu.quit)
        dongu.exec()

    def kaydet(pencere, ad: str) -> None:
        yol = hedef / f"{ad}.png"
        if pencere.grab().save(str(yol)):
            print(f"  {yol.name}: {pencere.width()}×{pencere.height()}", flush=True)
        else:
            print(f"  {yol.name}: kaydedilemedi", flush=True)

    ctl = EkleController(use_llm=False, ocr=True)
    ctl.petition, ctl.client_folder = gecici / "dilekce_ornek.docx", gecici / "client_folder"
    ctl.output_dir = gecici / "cikti"
    ctl.run_analysis(lambda *_a: False)

    pencere = MainWindow(controller=ctl, poll_ollama=False, show_summary=False)
    pencere.setStyleSheet(style.QSS)
    pencere.show()
    pencere.refresh_all()
    for en, boy in BOYUTLAR:
        pencere.resize(en, boy)
        bekle()
        kaydet(pencere, f"ana_{en}x{boy}")

    hakkinda = HakkindaDialog(pencere)
    hakkinda.setStyleSheet(style.QSS)
    hakkinda.show()
    bekle()
    kaydet(hakkinda, "hakkinda")
    hakkinda.close()

    bos = MainWindow(poll_ollama=False, show_summary=False)
    bos.setStyleSheet(style.QSS)
    bos.resize(*BOYUTLAR[1])
    pencere.close()
    bos.show()
    bos.rehberi_baslat(yeniden=True)
    bekle()
    kaydet(bos, "ilk_acilis_kilavuzu")
    bos.close()
    shutil.rmtree(gecici, ignore_errors=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sayac = threading.Timer(SURE_SINIRI, _sure_doldu)
    sayac.daemon = True
    sayac.start()
    sys.exit(main(Path(sys.argv[1]).resolve()))
