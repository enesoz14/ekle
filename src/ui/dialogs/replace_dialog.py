"""'Yerine Belge Seç…' penceresi: klasördeki dosyalar (dosya → içindeki belgeler), bu eke en yakın adaylar,
arama, küçük önizleme ve sayfa aralığı. Seçimi ``selection()`` verir; değişikliği denetleyici yapar."""

from __future__ import annotations

import logging
from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QSpinBox, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from src.ai_local.document_splitter import fold_text
from src.parsers.client_folder_indexer import ensure_pdf
from src.ui import style
from src.ui.controller import EkleController
from src.ui.render import CIZIM_HATASI, render_page

log = logging.getLogger("ekle.ui")

ROLE_SRC = Qt.ItemDataRole.UserRole          # (document_id, segment_id | None)
PREVIEW_W = 300


def _pages(rng) -> str:
    a, b = rng
    return f"s. {a}" if a == b else f"s. {a}–{b}"


def _locative(n: int) -> str:
    """'EK-4'te' / 'EK-10'da' için ek — sayının okunuşuna göre (te/ta/de/da)."""
    return style.annex_locative(n)


def in_annex_text(annex: Optional[int]) -> str:
    return f"EK-{annex}'{_locative(annex)}" if annex else ""


class ReplaceDocumentDialog(QDialog):
    def __init__(self, ctl: EkleController, match_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.match_id = match_id
        m = ctl.match_by_id(match_id)
        if m is None:
            raise ValueError("Eşleşme bulunamadı")
        self._old_key = ctl._target_key(m.document_id, m.segment_id)
        self._cur_doc = None
        self._cur_seg = None
        self._cur_default = (1, 1)
        self._pv_index = 0
        self.setWindowTitle("Yerine Belge Seç")
        self.setModal(True)
        self.resize(1040, 680)
        self.setMinimumSize(900, 600)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        head = QLabel(f"<b>{ctl.match_label(m)}</b> için yerine konacak belgeyi seçin")
        head.setObjectName("sectionTitle")
        root.addWidget(head)
        a, b = ctl.page_range(m)
        sub = QLabel(f"Şu an: {ctl.file_name(m)} · {_pages((a, b))}. Seçtiğiniz belge, bunun yerine aynı sırada girer; "
                     "Belge No., damga ve çeviri sırası korunur.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        root.addWidget(sub)

        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, 1)

        # ---- sol: adaylar + arama + dosya ağacı
        left = QVBoxLayout()
        left.setSpacing(6)
        body.addLayout(left, 3)
        cap = QLabel("Bu eke en yakın adaylar")
        cap.setObjectName("sectionTitle")
        left.addWidget(cap)
        self.cands = QListWidget()
        self.cands.setMaximumHeight(132)
        self.cands.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.cands.itemClicked.connect(self._on_candidate)
        left.addWidget(self.cands)
        cap2 = QLabel("Klasördeki tüm dosyalar")
        cap2.setObjectName("sectionTitle")
        left.addWidget(cap2)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Dosya veya belge adında ara…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        left.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Dosya / içindeki belgeler", "Sayfa", "Durum"])
        self.tree.setIndentation(18)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.tree.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(self._on_tree)
        self.tree.itemDoubleClicked.connect(lambda *_: self._ok.isEnabled() and self.accept())
        left.addWidget(self.tree, 1)

        # ---- sağ: önizleme + sayfa aralığı
        right = QVBoxLayout()
        right.setSpacing(6)
        body.addLayout(right, 2)
        cap3 = QLabel("Önizleme")
        cap3.setObjectName("sectionTitle")
        right.addWidget(cap3)
        frame = QFrame()
        frame.setObjectName("card")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(8, 8, 8, 8)
        self.pv_caption = QLabel("Soldan bir belge seçin")
        self.pv_caption.setObjectName("muted")
        self.pv_caption.setWordWrap(True)
        fl.addWidget(self.pv_caption)
        self.pv = QLabel()
        self.pv.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.pv.setMinimumHeight(330)
        fl.addWidget(self.pv, 1)
        nav = QHBoxLayout()
        self.pv_prev = QToolButton()
        self.pv_prev.setText("◀")
        self.pv_next = QToolButton()
        self.pv_next.setText("▶")
        self.pv_pos = QLabel("")
        self.pv_pos.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pv_prev.clicked.connect(lambda: self._pv_go(-1))
        self.pv_next.clicked.connect(lambda: self._pv_go(1))
        nav.addWidget(self.pv_prev)
        nav.addWidget(self.pv_pos, 1)
        nav.addWidget(self.pv_next)
        fl.addLayout(nav)
        right.addWidget(frame, 1)

        rng = QHBoxLayout()
        rng.addWidget(QLabel("Sayfa aralığı:"))
        self.sp_from = QSpinBox()
        self.sp_to = QSpinBox()
        for s in (self.sp_from, self.sp_to):
            s.setMinimum(1)
            s.setMaximum(1)
            s.setEnabled(False)
            s.valueChanged.connect(self._on_range)
        rng.addWidget(self.sp_from)
        rng.addWidget(QLabel("–"))
        rng.addWidget(self.sp_to)
        self.total_lbl = QLabel("")
        self.total_lbl.setObjectName("muted")
        rng.addWidget(self.total_lbl)
        rng.addStretch(1)
        right.addLayout(rng)
        hint = QLabel("Varsayılan, seçtiğiniz belgenin kendi sayfalarıdır. Dosyanın yalnız bir bölümü gerekiyorsa "
                      "aralığı daraltın; dosyanın tamamını da seçebilirsiniz.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        right.addWidget(hint)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._ok = box.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("Seç ve Değiştir")
        self._ok.setObjectName("primary")
        self._ok.setEnabled(False)
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        root.addWidget(box)

        self._fill_tree()
        self._fill_candidates()

    # ------------------------------------------------------------------ kurma
    def _fill_tree(self) -> None:
        self.tree.clear()
        gray = Qt.GlobalColor.gray
        for e in self.ctl.document_tree():
            d = e["doc"]
            name = d.original_name + (f"  ·  {e['label']}" if e["label"] else "")
            top = QTreeWidgetItem(self.tree, [name, _pages(e["pages"]), in_annex_text(e["annex"])])
            top.setData(0, ROLE_SRC, (d.id, None))
            top.setToolTip(0, name)
            if e["parts"]:
                f = top.font(0)
                f.setBold(True)
                top.setFont(0, f)
            for p in e["parts"]:
                ch = QTreeWidgetItem(top, [p["label"], _pages(p["pages"]), in_annex_text(p["annex"])])
                ch.setData(0, ROLE_SRC, (d.id, p["seg"].id))
                ch.setToolTip(0, p["label"])
                if p["annex"]:
                    ch.setForeground(2, gray)
            if e["annex"]:
                top.setForeground(2, gray)
            top.setExpanded(bool(e["parts"]))

    def _fill_candidates(self) -> None:
        self.cands.clear()
        items = self.ctl.replacement_candidates(self.match_id)
        for c in items:
            d, seg = c["doc"], c["seg"]
            text = f"{d.original_name}  ·  {c['label']}" if c["label"] else d.original_name
            text += f"  ({_pages(c['pages'])})"
            note = in_annex_text(c["annex"]) if c["annex"] else "açıkta"
            it = QListWidgetItem(f"{text}   —   {note}")
            it.setData(ROLE_SRC, (d.id, seg.id if seg else None))
            it.setToolTip(text)
            self.cands.addItem(it)
        if not items:
            it = QListWidgetItem("Yakın aday bulunamadı; aşağıdaki listeden seçin.")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.cands.addItem(it)

    def _find_item(self, doc_id: str, seg_id: Optional[str]) -> Optional[QTreeWidgetItem]:
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top.data(0, ROLE_SRC) == (doc_id, seg_id):
                return top
            for j in range(top.childCount()):
                if top.child(j).data(0, ROLE_SRC) == (doc_id, seg_id):
                    return top.child(j)
        return None

    # --------------------------------------------------------------- seçim
    def _on_candidate(self, it: QListWidgetItem) -> None:
        src = it.data(ROLE_SRC)
        if not src:
            return
        t = self._find_item(*src)
        if t is not None:
            self.search.clear()
            self.tree.setCurrentItem(t)
            self.tree.scrollToItem(t)

    def _on_tree(self, cur: Optional[QTreeWidgetItem], _prev) -> None:
        if cur is None:
            return
        doc_id, seg_id = cur.data(0, ROLE_SRC)
        d = self.ctl.doc_by_id(doc_id)
        if d is None:
            return
        self._cur_doc = d
        self._cur_seg = seg_id
        seg = next((s for s in d.segments if s.id == seg_id), None) if seg_id else None
        n = max(d.page_count, 1)
        self._cur_default = seg.page_range if seg else (1, n)
        for s in (self.sp_from, self.sp_to):
            s.blockSignals(True)
            s.setEnabled(True)
            s.setMaximum(n)
        self.sp_from.setValue(self._cur_default[0])
        self.sp_to.setValue(self._cur_default[1])
        for s in (self.sp_from, self.sp_to):
            s.blockSignals(False)
        self.total_lbl.setText(f"/ {n} sayfa")
        self._pv_index = self._cur_default[0] - 1
        self._render_preview()
        self._update_ok()

    def _on_range(self) -> None:
        if self.sp_from.value() > self.sp_to.value():
            sender = self.sender()
            if sender is self.sp_from:
                self.sp_to.blockSignals(True)
                self.sp_to.setValue(self.sp_from.value())
                self.sp_to.blockSignals(False)
            else:
                self.sp_from.blockSignals(True)
                self.sp_from.setValue(self.sp_to.value())
                self.sp_from.blockSignals(False)
        self._pv_index = self.sp_from.value() - 1
        self._render_preview()
        self._update_ok()

    def _range(self) -> tuple[int, int]:
        return self.sp_from.value(), self.sp_to.value()

    def _update_ok(self) -> None:
        if self._cur_doc is None:
            self._ok.setEnabled(False)
            return
        same = (self.ctl._target_key(self._cur_doc.id, self._cur_seg) == self._old_key
                and self._range() == self._cur_default)
        self._ok.setEnabled(not same)

    def selection(self) -> Optional[tuple[str, Optional[str], Optional[tuple[int, int]]]]:
        """(document_id, segment_id | None, page_range | None). page_range yalnız kullanıcı varsayılan aralığı
        değiştirdiyse dolu olur (1 tabanlı, kapsayıcı)."""
        if self._cur_doc is None:
            return None
        rng = self._range()
        return self._cur_doc.id, self._cur_seg, (rng if rng != self._cur_default else None)

    # ---------------------------------------------------------------- arama
    def _filter(self, text: str) -> None:
        q = fold_text(text.strip())
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top_hit = not q or q in fold_text(top.text(0))
            any_child = False
            for j in range(top.childCount()):
                ch = top.child(j)
                hit = top_hit or q in fold_text(ch.text(0))
                ch.setHidden(not hit)
                any_child = any_child or hit
            top.setHidden(not (top_hit or any_child))
            if q and top.childCount():
                top.setExpanded(True)

    # ------------------------------------------------------------ önizleme
    def _pv_go(self, delta: int) -> None:
        a, b = self._range()
        self._pv_index = max(a - 1, min(self._pv_index + delta, b - 1))
        self._render_preview()

    def _render_preview(self) -> None:
        d = self._cur_doc
        if d is None:
            return
        a, b = self._range()
        self._pv_index = max(a - 1, min(self._pv_index, b - 1))
        self.pv_caption.setText(f"{d.original_name} — Sayfa {self._pv_index + 1}")
        self.pv_pos.setText(f"{self._pv_index - a + 2} / {b - a + 1}")
        self.pv_prev.setEnabled(self._pv_index > a - 1)
        self.pv_next.setEnabled(self._pv_index < b - 1)
        try:
            pdf = ensure_pdf(d, self.ctl.work_dir)
            dpr = self.devicePixelRatioF() or 1.0
            img = render_page(pdf, self._pv_index, int(PREVIEW_W * dpr))
            pm = QPixmap.fromImage(img)
            pm.setDevicePixelRatio(dpr)
            self.pv.setPixmap(pm)
            self.pv.setText("")
        except Exception:  # noqa: BLE001
            log.exception("Önizleme çizilemedi")
            self.pv.setPixmap(QPixmap())
            self.pv.setText(CIZIM_HATASI)
