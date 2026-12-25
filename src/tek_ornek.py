"""Tek örnek koruması: EKLE ikinci kez başlatılırsa yeni pencere açılmaz, çalışan pencere öne gelir.

18.11.2026 gözlemi: kurulum sonunda açılan EKLE simge durumunda kalınca ikinci tıklama ikinci bir EKLE başlattı ve
iki süreç aynı anda model indirmeye girişti. Yerel adlandırılmış kanal (Windows: named pipe; Mac/Linux: yerel soket)
kullanılır; ağa çıkmaz, bağlantı noktası açmaz, kullanıcı verisi taşımaz (yalnız "aç" isteği ve "tamam" yanıtı).

Akış: ``ana_pencereyi_hazirla`` → çalışan örnek varsa ona haber verilir (``True`` döner; çağıran çıkar); yoksa bu süreç
kanalı dinlemeye başlar ve istek gelince ``one_getir`` geri çağrısı çalışır. Çalışan örnek yanıt vermezse (takılmış)
ikinci süreç yine de açılır; kanal alınamazsa koruma sessizce devre dışı kalır (uygulama açılışı hiçbir koşulda
engellenmez). ``EKLE_TEK_ORNEK=0`` korumayı kapatır (geliştirme/test).
"""

from __future__ import annotations

import logging
import os
import tempfile
import time
from typing import Callable, Optional

from PyQt6.QtCore import QLockFile, QObject
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("ekle")

ORNEK_ISTEGI = b"ac\n"
ORNEK_YANITI = b"tamam\n"
KAPALI_DEGISKENI = "EKLE_TEK_ORNEK"


def etkin() -> bool:
    return os.environ.get(KAPALI_DEGISKENI, "1").strip() != "0"


def kanal_adi() -> str:
    """Kullanıcıya özel kanal adı (aynı bilgisayarda farklı Windows kullanıcıları birbirini engellemesin)."""
    kullanici = os.environ.get("USERNAME") or os.environ.get("USER") or "kullanici"
    guvenli = "".join(c if c.isalnum() else "_" for c in kullanici)
    return f"EKLE-tek-ornek-{guvenli}"


#: Çalışan örnek açılışta ana pencereyi kurarken (birkaç sn) olay döngüsü meşguldür ve yanıtı geç verir; çift
#: tıklamada ikinci süreç bu sürede pes ederse iki EKLE açılır (24.11 paketli deneme). Gerçekten takılmış örnek için üst sınır.
YANIT_BEKLEME_MS = 20000


def mevcut_ornege_bildir(ad: Optional[str] = None, bekleme_ms: int = 1500, yanit_bekleme_ms: int = YANIT_BEKLEME_MS) -> bool:
    """Çalışan bir EKLE örneği varsa ona "aç" der ve yanıtını bekler. Yanıt gelirse True."""
    soket = QLocalSocket()
    soket.connectToServer(ad or kanal_adi())
    if not soket.waitForConnected(bekleme_ms):
        return False
    try:
        from src.plat import sistem

        sistem.one_getirme_izni_ver()          # çalışan pencere ön plana çıkabilsin (Windows kısıtı)
        soket.write(ORNEK_ISTEGI)
        soket.flush()
        # Mac/Linux'ta flush() her şeyi hemen yazar; bekleyecek veri yokken waitForBytesWritten False döner.
        if soket.bytesToWrite() and not soket.waitForBytesWritten(bekleme_ms):
            return False
        if not soket.waitForReadyRead(yanit_bekleme_ms):
            return False                       # bağlandı ama uzun süre yanıt yok: takılmış örnek, bu süreç açılsın
        return bytes(soket.readAll()).startswith(ORNEK_YANITI.strip())
    finally:
        soket.disconnectFromServer()
        soket.abort()


_kilitler: dict[str, QLockFile] = {}


def _kilit_yolu(ad: str) -> str:
    return os.path.join(tempfile.gettempdir(), f"{ad}.lock")


def birincil_mi(ad: Optional[str] = None) -> bool:
    """Kilidi almayı dener: alınırsa bu süreç BİRİNCİL örnektir (kilit süreç sonuna dek tutulur). Kilit zamana göre
    bayatlamaz; yalnız sahibi ölmüşse (çökme) Qt eski kilidi temizler."""
    ad = ad or kanal_adi()
    if ad in _kilitler:
        return True
    kilit = QLockFile(_kilit_yolu(ad))
    kilit.setStaleLockTime(0)
    if kilit.tryLock(0):
        _kilitler[ad] = kilit
        return True
    return False


def kilidi_birak(ad: Optional[str] = None) -> None:
    kilit = _kilitler.pop(ad or kanal_adi(), None)
    if kilit is not None:
        kilit.unlock()


def birincil_ornege_bildir(ad: Optional[str] = None, toplam_ms: int = 30000,
                           yanit_bekleme_ms: int = YANIT_BEKLEME_MS) -> bool:
    """Kilidi tutan birincil örneğe haber verir. Birincil örnek açılışta olabilir (kanalı henüz dinlemiyor,
    olay döngüsü meşgul): bağlanana ve yanıt alana dek ``toplam_ms`` boyunca denenir. Birincil ölmüşse (kilit
    alınabiliyorsa) ya da süre dolarsa False döner; kilit alındıysa çağıran birincil olur."""
    ad = ad or kanal_adi()
    bitis = time.monotonic() + toplam_ms / 1000
    while True:
        kalan_ms = int((bitis - time.monotonic()) * 1000)
        if kalan_ms <= 0:
            return False
        if birincil_mi(ad):                    # birincil ölmüş: kilit artık bizim
            return False
        if mevcut_ornege_bildir(ad, min(300, kalan_ms), min(yanit_bekleme_ms, kalan_ms)):
            return True
        time.sleep(0.2)


class TekOrnekSunucusu(QObject):
    """Çalışan örnekte kanalı dinler; istek gelince ``one_getir()`` çağırır ve "tamam" yanıtlar."""

    def __init__(self, one_getir: Callable[[], None], ad: Optional[str] = None) -> None:
        super().__init__()
        self._one_getir = one_getir
        self._ad = ad or kanal_adi()
        self._sunucu = QLocalServer(self)
        self._sunucu.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)   # yalnız bu kullanıcı
        self._sunucu.newConnection.connect(self._baglanti)

    def baslat(self) -> bool:
        QLocalServer.removeServer(self._ad)    # çökmeden kalan eski soket dosyası (Mac/Linux); Windows'ta etkisiz
        if self._sunucu.listen(self._ad):
            return True
        log.warning("Tek örnek kanalı açılamadı (%s): %s", self._ad, self._sunucu.errorString())
        return False

    def durdur(self) -> None:
        self._sunucu.close()

    def _baglanti(self) -> None:
        while self._sunucu.hasPendingConnections():
            soket = self._sunucu.nextPendingConnection()
            if soket is None:
                continue
            soket.readyRead.connect(lambda s=soket: self._istek_geldi(s))
            soket.disconnected.connect(soket.deleteLater)
            if soket.bytesAvailable():
                self._istek_geldi(soket)

    def _istek_geldi(self, soket: QLocalSocket) -> None:
        veri = bytes(soket.readAll())
        if not veri.startswith(ORNEK_ISTEGI.strip()):
            return
        try:
            self._one_getir()
        except Exception:                      # noqa: BLE001 — istek hiçbir koşulda uygulamayı düşürmemeli
            log.warning("Çalışan EKLE penceresi öne getirilemedi", exc_info=True)
        soket.write(ORNEK_YANITI)
        soket.flush()
        soket.disconnectFromServer()
