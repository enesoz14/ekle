"""Uygulama günlüğü: logs/ekle.log (dönen dosya) + arayüzdeki "Günlük" paneli.

Tüm modüller standart ``logging`` ile yazar; arayüz yalnızca bu köprü üzerinden beslenir,
böylece dosyada ve ekranda aynı satırlar görünür.
"""

from __future__ import annotations

import logging
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from src import gunluk_maske
from src.plat import yollar

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = yollar.gunluk_dizini()  # geliştirme: <proje>/logs; paketli: Windows %LOCALAPPDATA%\EKLE\logs, Mac ~/Library/Logs/EKLE
LOG_FILE = LOG_DIR / "ekle.log"
APP_LOGGERS = ("src", "ekle")
FILE_FORMAT = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"


class MaskeliBicimleyici(logging.Formatter):
    """Günlük dosyası ve stderr için: kaydın kopyasını biçimler, ``gizli`` parçaları ve adları temizler."""

    def format(self, record: logging.LogRecord) -> str:
        try:
            kopya = logging.makeLogRecord(dict(record.__dict__))
            kopya.msg = _dosya_degeri(record.msg)
            if isinstance(record.args, dict):
                kopya.args = {k: _dosya_degeri(v) for k, v in record.args.items()}
            elif record.args:
                kopya.args = tuple(_dosya_degeri(v) for v in record.args)
            if record.exc_info:
                kopya.exc_text = None
            satir = gunluk_maske.maskele(super().format(kopya))
            return satir.encode("utf-8", "backslashreplace").decode("utf-8")
        except Exception:  # noqa: BLE001 - hiçbir durumda ham satıra dönülmez
            zaman = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.created))
            return f"{zaman} {record.levelname} {record.name}: günlük satırı gizlenemediği için yazılmadı"


def _dosya_degeri(v: object) -> object:
    if isinstance(v, gunluk_maske.gizli):
        return v.gunlukte
    if isinstance(v, (list, tuple)):
        return type(v)(_dosya_degeri(x) for x in v)
    return gunluk_maske.etiket_ara(v) or v


def stderr_isleyicisi() -> logging.Handler:
    """stderr'e yazan işleyici. Bağlı yapay zekâ uygulaması ``EKLE-mcp`` sürecinin stderr'ini kendi günlüğüne kaydeder;
    bu yüzden belge adları burada da gizlenir."""
    h = logging.StreamHandler()
    h.setFormatter(MaskeliBicimleyici("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    return h


def setup_file_logging(log_file: Path = LOG_FILE, level: int = logging.INFO) -> Path:
    """Kök günlüğe dönen dosya işleyicisi ekler (2 MB x 5). Tekrar çağrılırsa ikinci kez eklemez."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(min(root.level or level, level))
    for h in root.handlers:
        if isinstance(h, RotatingFileHandler) and Path(h.baseFilename) == log_file.resolve():
            return log_file
    fh = RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(MaskeliBicimleyici(FILE_FORMAT))
    fh.setLevel(level)
    root.addHandler(fh)
    for name in APP_LOGGERS:
        logging.getLogger(name).setLevel(level)
    return log_file


class CallbackHandler(logging.Handler):
    """Uygulama günlüklerini ``emit_fn(satır)`` ile iletir (Qt sinyali gibi, iş parçacığı güvenli)."""

    def __init__(self, emit_fn: Callable[[str], None], level: int = logging.INFO) -> None:
        super().__init__(level)
        self._emit_fn = emit_fn
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S"))
        self.addFilter(lambda r: r.name.split(".")[0] in APP_LOGGERS)

    def sok(self, *_args) -> None:
        """Kendini kök günlükten çıkarır. Qt ``destroyed`` sinyaline bu bağlı yöntem verilir: lambda, çöp
        toplayıcı onu temizledikten sonra çağrılabildiği için Mac'te süreci çökertiyordu."""
        detach(self)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            if record.levelno >= logging.WARNING:
                line = line.replace("  ", f"  {record.levelname}: ", 1)
            self._emit_fn(line)
        except Exception:  # noqa: BLE001
            self.handleError(record)


def attach_callback(emit_fn: Callable[[str], None], level: int = logging.INFO) -> CallbackHandler:
    h = CallbackHandler(emit_fn, level)
    logging.getLogger().addHandler(h)
    for name in APP_LOGGERS:
        lg = logging.getLogger(name)
        if lg.level == logging.NOTSET or lg.level > level:
            lg.setLevel(level)
    return h


def detach(handler: logging.Handler) -> None:
    logging.getLogger().removeHandler(handler)
