"""Açılışta arka planda güncelleme denetimi; varsa kullanıcıya sorar, indirir, kurar ve yeniden başlatır."""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal
from PyQt6.QtWidgets import QApplication, QMessageBox, QProgressDialog, QWidget

from src import ayarlar, updater
from src.plat import sistem
from src.version import APP_VERSION, UPDATE_MANIFEST_URL

log = logging.getLogger("ekle.updater")


class _CheckThread(QThread):
    found = pyqtSignal(object)

    def run(self) -> None:
        self.found.emit(updater.check_for_update(UPDATE_MANIFEST_URL))


class _DownloadThread(QThread):
    progress = pyqtSignal(int, int)
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, info: updater.UpdateInfo) -> None:
        super().__init__()
        self._info = info

    def run(self) -> None:
        try:
            path = updater.download_installer(
                self._info, self.progress.emit, self.isInterruptionRequested
            )
            self.done.emit(str(path))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class UpdateFlow(QObject):
    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._win = window
        self._check: Optional[_CheckThread] = None
        self._dl: Optional[_DownloadThread] = None
        self._dlg: Optional[QProgressDialog] = None

    def start(self) -> None:
        if not UPDATE_MANIFEST_URL or not getattr(sys, "frozen", False) or not sistem.guncelleme_destekleniyor():
            # geliştirme sürümünde, adres tanımsızken ya da Mac'te (Mac güncelleyicisi Aşama 6) kendini güncellemez
            return
        if not ayarlar.guncelleme_denetimi_acik():   # kullanıcı kapattı: hiç ağ isteği yapılmaz
            return
        self._check = _CheckThread()
        self._check.found.connect(self._on_found)
        self._check.start()

    def _on_found(self, info) -> None:
        if info is None:
            return
        notes = f"\n\n{info.notes}" if info.notes else ""
        ans = QMessageBox.question(
            self._win,
            "Güncelleme var",
            f"EKLE'nin yeni sürümü yayınlandı: {info.version} (mevcut: {APP_VERSION}).{notes}\n\n"
            "Şimdi güncellensin mi? Güncelleme indirilip kurulacak ve uygulama yeniden başlatılacaktır.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._dlg = QProgressDialog("Güncelleme indiriliyor…", "İptal", 0, 100, self._win)
        self._dlg.setWindowTitle("EKLE güncelleniyor")
        self._dlg.setMinimumDuration(0)
        self._dl = _DownloadThread(info)
        self._dl.progress.connect(self._on_progress)
        self._dl.done.connect(self._on_done)
        self._dl.failed.connect(self._on_failed)
        self._dlg.canceled.connect(self._dl.requestInterruption)
        self._dl.start()

    def _on_progress(self, done: int, total: int) -> None:
        if self._dlg and total:
            self._dlg.setValue(min(99, int(done * 100 / total)))

    def _on_failed(self, msg: str) -> None:
        if self._dlg:
            self._dlg.reset()
        log.warning("Güncelleme başarısız: %s", msg)
        QMessageBox.warning(self._win, "Güncelleme yapılamadı", msg)

    def _on_done(self, path: str) -> None:
        if self._dlg:
            self._dlg.setValue(100)
        log.info("Güncelleme kuruluyor: %s", path)
        # Sessiz kurulum: uygulama kapatılır, kurulum bitince EKLE otomatik yeniden açılır.
        subprocess.Popen(  # noqa: S603
            [path, "/SILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/NORESTART"],
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )
        QApplication.quit()
