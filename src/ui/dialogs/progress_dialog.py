"""İşlem başlatıldığında ekranın ortasında açılan ilerleme penceresi.

Her adım: solda durum simgesi (sürerken dönen halka), ortada adım adı, sağda yüzde.
Sayılabilir adımlarda (belge okuma, ayırma, çeviri) yüzde gerçek ilerlemedir; diğerlerinde
geçen süreye göre tahmini ilerler ve adım bitince %100 olur.
"""

from __future__ import annotations

import math
import time
from typing import Optional

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from src.ui.style import BORDER, PANEL
from src.ui.widgets.common import StepIcon

CORNER_RADIUS = 18

# Tahmini ilerleme için adım başına zaman sabiti (sn); büyüdükçe yüzde daha yavaş artar.
EST_TAU = {"analyze": 25.0, "decide": 6.0, "index": 30.0, "split": 10.0, "match": 20.0,
           "translate": 60.0, "export": 12.0}
EST_CAP = 95.0


def _repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


class _StepRow(QFrame):
    def __init__(self, label: str) -> None:
        super().__init__()
        self.setObjectName("stepRow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 14, 9)
        lay.setSpacing(12)
        self.icon = StepIcon(22)
        self.label = QLabel(label)
        self.label.setObjectName("stepLabel")
        self.detail = QLabel("")
        self.detail.setObjectName("muted")
        self.pct = QLabel("")
        self.pct.setObjectName("stepPct")
        self.pct.setMinimumWidth(44)
        self.pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(self.label)
        text.addWidget(self.detail)
        self.detail.setVisible(False)
        lay.addWidget(self.icon)
        lay.addLayout(text, 1)
        lay.addWidget(self.pct)
        self.state = "pending"
        self.value = 0.0
        self.real = False
        self.started = 0.0
        self.set_state("pending")

    def set_state(self, state: str) -> None:
        self.state = state
        self.icon.set_state(state)
        for w in (self, self.label, self.pct):
            w.setProperty("state", state)
            _repolish(w)
        if state == "pending":
            self.pct.setText("")
        elif state == "done":
            self.set_value(100.0)
            self.detail.setVisible(False)
        elif state == "active":
            self.started = time.monotonic()
            self.set_value(0.0)

    def set_value(self, v: float) -> None:
        self.value = max(self.value if self.state == "active" else 0.0, min(100.0, v))
        self.pct.setText(f"%{int(self.value)}")

    def set_detail(self, text: str) -> None:
        self.detail.setText(text)
        self.detail.setVisible(bool(text))


class ProgressDialog(QDialog):
    cancelRequested = pyqtSignal()

    def __init__(self, title: str, steps: list[tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("progress")
        self.setModal(True)
        # Başlık çubuğu yok (uygulama adı görünmez), köşeler yuvarlak, pencere taşınamaz.
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumWidth(500)
        self._t0 = time.monotonic()
        self._finished = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(10)
        head = QHBoxLayout()
        self.title = QLabel(title)
        self.title.setObjectName("progTitle")
        self.elapsed = QLabel("0:00")
        self.elapsed.setObjectName("muted")
        head.addWidget(self.title, 1)
        head.addWidget(self.elapsed)
        lay.addLayout(head)
        self.subtitle = QLabel("Lütfen bekleyin; belgeler bu bilgisayarda işleniyor.")
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        lay.addWidget(self.subtitle)

        self.overall = QProgressBar()
        self.overall.setRange(0, 1000)
        self.overall.setTextVisible(False)
        lay.addWidget(self.overall)

        self.rows: dict[str, _StepRow] = {}
        box = QVBoxLayout()
        box.setSpacing(2)
        for key, label in steps:
            r = _StepRow(label)
            self.rows[key] = r
            box.addWidget(r)
        lay.addLayout(box)

        self.details_btn = QPushButton("Ayrıntıları göster")
        self.details_btn.setObjectName("ghost")
        self.details_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.details_btn.clicked.connect(self._toggle_details)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1500)
        self.log.setMinimumHeight(170)
        self.log.setVisible(False)

        foot = QHBoxLayout()
        foot.addWidget(self.details_btn)
        foot.addStretch(1)
        self.cancel_btn = QPushButton("İptal")
        self.cancel_btn.clicked.connect(self._cancel)
        self.close_btn = QPushButton("Kapat")
        self.close_btn.setObjectName("dark")
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setVisible(False)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.close_btn)
        lay.addWidget(self.log)
        lay.addLayout(foot)

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ---------------------------------------------------------------- adımlar
    def current(self) -> Optional[str]:
        return next((k for k, r in self.rows.items() if r.state == "active"), None)

    def activate(self, key: str) -> None:
        """Adımı başlatır; önceki tüm adımları tamamlanmış sayar."""
        if key not in self.rows:
            return
        if self.rows[key].state == "active":
            return
        keys = list(self.rows)
        for k in keys[:keys.index(key)]:
            if self.rows[k].state != "done":
                self.rows[k].set_state("done")
        self.rows[key].set_state("active")
        self._update_overall()

    def set_fraction(self, key: str, frac: float, detail: str = "") -> None:
        """Gerçek ilerleme (0..1). Adım etkin değilse önce etkinleştirilir."""
        if key not in self.rows:
            return
        if self.rows[key].state != "active":
            self.activate(key)
        r = self.rows[key]
        r.real = True
        r.set_value(frac * 100.0)
        if detail:
            r.set_detail(detail)
        self._update_overall()

    def set_detail(self, key: str, text: str) -> None:
        if key in self.rows:
            self.rows[key].set_detail(text)

    def complete(self, key: str) -> None:
        if key in self.rows:
            self.rows[key].set_state("done")
            self._update_overall()

    def finish(self, ok: bool, message: str = "") -> None:
        self._finished = True
        self._timer.stop()
        self.elapsed.setText(self._fmt(time.monotonic() - self._t0))
        if ok:
            for r in self.rows.values():
                if r.state in ("active",):
                    r.set_state("done")
            self.overall.setValue(1000)
            self.title.setText("Tamamlandı")
            self.subtitle.setText(message or "İşlem başarıyla tamamlandı.")
        else:
            for r in self.rows.values():
                if r.state == "active":
                    r.set_state("failed")
            self.title.setText("İşlem durduruldu")
            self.subtitle.setText(message or "İşlem tamamlanamadı.")
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(True)
        self.show()

    # ---------------------------------------------------------------- günlük
    def append_log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _toggle_details(self) -> None:
        v = not self.log.isVisible()
        self.log.setVisible(v)
        self.details_btn.setText("Ayrıntıları gizle" if v else "Ayrıntıları göster")
        self.adjustSize()
        self._center_on_parent()

    # ----------------------------------------------------------------- iç
    def _cancel(self) -> None:
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setText("İptal ediliyor…")
        self.subtitle.setText("İptal istendi; sürmekte olan adım bitince durdurulacak.")
        self.cancelRequested.emit()

    @staticmethod
    def _fmt(sec: float) -> str:
        sec = int(sec)
        return f"{sec // 60}:{sec % 60:02d}"

    def _tick(self) -> None:
        self.elapsed.setText(self._fmt(time.monotonic() - self._t0))
        for key, r in self.rows.items():
            if r.state == "active" and not r.real:
                t = time.monotonic() - r.started
                r.set_value(EST_CAP * (1 - math.exp(-t / EST_TAU.get(key, 15.0))))
        self._update_overall()

    def _update_overall(self) -> None:
        if not self.rows:
            return
        total = sum(100.0 if r.state == "done" else (r.value if r.state == "active" else 0.0)
                    for r in self.rows.values())
        self.overall.setValue(int(total / len(self.rows) * 10))

    def reject(self) -> None:  # Esc: sürerken kapatma yerine iptal iste
        if self._finished:
            super().reject()
        else:
            self._cancel()

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(BORDER), 1))
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(rect, CORNER_RADIUS, CORNER_RADIUS)

    def _center_on_parent(self) -> None:
        par = self.parentWidget()
        if par is not None:
            g = self.frameGeometry()
            g.moveCenter(par.frameGeometry().center())
            self.move(g.topLeft())

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._center_on_parent()

    # Pencere sabit: başlık çubuğu olmadığı gibi, olası taşıma girişimleri de yok sayılır.
    def mousePressEvent(self, e) -> None:  # noqa: N802
        e.accept()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        e.accept()
