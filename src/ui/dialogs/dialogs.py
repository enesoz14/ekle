"""Modal diyaloglar (hepsi Türkçe)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QAbstractItemView, QWidget,
)

from src.models.schemas import ExportResult
from src.plat import sistem
from src.ui.controller import (
    Q_CANDIDATE, Q_CANDIDATE_TEXT, Q_DELIL_EK, Q_DEVAM, Q_FOREIGN, Q_FOREIGN_TEXT, Q_MOVE, Q_NUMBERING, Q_NUMBERING_TEXT, Q_SUGGEST, Q_SUGGEST_TEXT, Q_TABLE, Q_TABLE_TEXT,
)


def _yes_no(box: QDialogButtonBox, yes_text: str = "Evet", no_text: str = "Hayır") -> None:
    box.button(QDialogButtonBox.StandardButton.Yes).setText(yes_text)
    box.button(QDialogButtonBox.StandardButton.No).setText(no_text)
    box.button(QDialogButtonBox.StandardButton.Yes).setObjectName("primary")


class NumberingDialog(QDialog):
    """Tutarlılık sorunları + önerilen eski -> yeni eşleme ve onay sorusu."""

    def __init__(self, ctx: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ek Numaralandırma Denetimi")
        self.setModal(True)
        self.resize(620, 520)
        lay = QVBoxLayout(self)
        rep = ctx["report"]
        head = QLabel("Dilekçede ek numaralandırmasıyla ilgili tutarsızlıklar bulundu:")
        head.setObjectName("sectionTitle")
        lay.addWidget(head)
        summary = []
        if rep.missing_annexes:
            summary.append("Atlanan ekler: " + ", ".join(rep.missing_annexes))
        if rep.duplicate_annexes:
            summary.append("Mükerrer ekler: " + ", ".join(rep.duplicate_annexes))
        if summary:
            lay.addWidget(QLabel("  ·  ".join(summary)))
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText("\n".join(f"• {i.message}" for i in ctx["issues"]))
        lay.addWidget(txt, 1)

        lay.addWidget(self._lbl("Önerilen numara eşlemesi (eski → yeni):"))
        mapping = ctx.get("mapping", {})
        tbl = QTableWidget(len(mapping), 3)
        tbl.setHorizontalHeaderLabels(["Eski numara", "", "Yeni numara"])
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for r, (old, new) in enumerate(sorted(mapping.items())):
            on = ctx.get("etiket", "EK-")   # dilekçe yalnız "Delil N" yazıyorsa "Delil 2 → Delil 1"
            for c, v in enumerate((f"{on}{old}", "→", f"{on}{new}" + ("" if old != new else "  (değişmez)"))):
                it = QTableWidgetItem(v)
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                tbl.setItem(r, c, it)
        tbl.setMaximumHeight(min(40 + 28 * max(len(mapping), 1), 190))
        lay.addWidget(tbl)
        if not ctx.get("can_apply", True):
            n = QLabel("Not: Otomatik düzeltme yalnızca Word (.docx) dilekçelerde yapılabilir.")
            n.setObjectName("muted")
            lay.addWidget(n)
        report = ctx.get("report")
        if report is not None and getattr(report, "has_duplicates", False):
            d = QLabel("Aynı numara farklı belgeler için kullanılmış olabilir. “Hayır” derseniz numaralar değişmez; "
                       "aynı numaralı belgeler o ekin belgeleri (Belge No. 1, 2…) olarak birlikte sunulur.")
            d.setWordWrap(True)
            d.setObjectName("muted")
            lay.addWidget(d)
        q = QLabel(Q_NUMBERING_TEXT)
        q.setWordWrap(True)
        q.setObjectName("sectionTitle")
        lay.addWidget(q)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No)
        _yes_no(box)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.button(QDialogButtonBox.StandardButton.Yes).clicked.connect(self.accept)
        box.button(QDialogButtonBox.StandardButton.No).clicked.connect(self.reject)
        lay.addWidget(box)

    @staticmethod
    def _lbl(t: str) -> QLabel:
        l = QLabel(t)
        l.setObjectName("sectionTitle")
        return l


def ask_table(ctx: dict, parent: Optional[QWidget] = None) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Hukuki Deliller ve Ekler Tablosu")
    box.setText(Q_TABLE_TEXT)
    bilgi = ("Tablonun sütunları: Ek No, Belge Niteliği, İspat Konusu.\n"
             "Asıl dilekçe dosyanız değişmez; tablolu yeni bir kopyası kaydedilir.")
    uyari = str((ctx or {}).get("hmk_uyari") or "") if (ctx or {}).get("ispat_bos") else ""
    if uyari:     # S26 / HMK m.194/2: ispat konusu boş ek var
        box.setIcon(QMessageBox.Icon.Warning)
        bilgi += "\n\n" + uyari
    box.setInformativeText(bilgi)
    yes = box.addButton("Yine de ekle" if uyari else "Evet", QMessageBox.ButtonRole.YesRole)
    box.addButton("Vazgeç (düzenleyeyim)" if uyari else "Hayır", QMessageBox.ButtonRole.NoRole)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


_YZ_KARAR_METNI = {"bu_dilekce": "bu dilekçenin eki", "baska_belge": "başka belgenin eki", "atif_degil": "ek atfı değil"}


def yz_satiri(it: dict) -> str:
    """Y3: öğede yerel yapay zekâ önerisi varsa tek satırlık metin ("Yapay zekâ önerisi: … · güven %85 · gerekçe"),
    yoksa boş. ``yz_karar`` yoksa ``oneri`` (True/False) bilgisinden türetilir."""
    karar = str(it.get("yz_karar") or "")
    if not karar:
        oneri = it.get("oneri")
        if oneri is None and not it.get("gerekce"):
            return ""
        karar = "bu_dilekce" if oneri else ("baska_belge" if oneri is False else "")
    parca = [f"Yapay zekâ önerisi: {_YZ_KARAR_METNI.get(karar, karar) or 'gerekçe'}"]
    guven = it.get("guven")
    if isinstance(guven, (int, float)) and not isinstance(guven, bool):
        parca.append(f"güven %{int(round(guven))}")
    if it.get("gerekce"):
        parca.append(" ".join(str(it["gerekce"]).split())[:160])
    return " · ".join(parca)


def _yz_notu(lay: QVBoxLayout, ctx: dict, var: bool) -> None:
    """Pencere üstüne: sınıflayıcı atlandıysa kısa bilgi; öneri varsa 'kutular önerilere göre işaretlendi' notu."""
    if ctx.get("yz_bilgi"):
        b = QLabel(str(ctx["yz_bilgi"]))
        b.setObjectName("muted")
        b.setWordWrap(True)
        lay.addWidget(b)
    if var:
        n = QLabel("Kutular yerel yapay zekânın önerisine göre işaretlendi; kontrol edip değiştirebilirsiniz.")
        n.setObjectName("muted")
        n.setWordWrap(True)
        lay.addWidget(n)


class ForeignRefsDialog(QDialog):
    """Yalnızca şüpheli atıflar: işaretli = başka belgenin eki (varsayılan). İşareti kaldırılan bu dilekçenin eki."""

    def __init__(self, ctx: dict, parent: Optional[QWidget] = None) -> None:
        from PyQt6.QtWidgets import QCheckBox, QScrollArea

        super().__init__(parent)
        self.setWindowTitle("Başka belgeye ait olabilecek ek atıfları")
        self.setModal(True)
        self.resize(640, 380)
        lay = QVBoxLayout(self)
        q = QLabel(Q_FOREIGN_TEXT)
        q.setWordWrap(True)
        q.setObjectName("sectionTitle")
        lay.addWidget(q)
        hint = QLabel("İşareti kaldırdığınız atıflar bu dilekçenin eki sayılır ve numaralandırma buna göre yapılır.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        _yz_notu(lay, ctx, any(yz_satiri(it) for it in ctx.get("items", [])))
        body = QWidget()
        bl = QVBoxLayout(body)
        self.boxes: list[tuple[object, tuple[int, int]]] = []
        for it in ctx.get("items", []):
            ctxt = " ".join(it["context"].split())
            cb = QCheckBox(f"{it['label']} başka belgenin eki — “{ctxt[:150]}{'…' if len(ctxt) > 150 else ''}”")
            # işaretli = başka belge (varsayılan); yapay zekâ "bu dilekçenin eki" derse işaretsiz gelir
            cb.setChecked(it.get("oneri") is not True)
            cb.setStyleSheet("QCheckBox { padding: 4px 0; }")
            bl.addWidget(cb)
            yz = yz_satiri(it)
            if yz:
                cb.setToolTip(yz)
                lbl = QLabel(yz)
                lbl.setObjectName("muted")
                lbl.setWordWrap(True)
                lbl.setContentsMargins(24, 0, 0, 4)
                bl.addWidget(lbl)
            self.boxes.append((cb, tuple(it["key"])))
        bl.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(body)
        lay.addWidget(sc, 1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Tamam")
        box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        box.accepted.connect(self.accept)
        lay.addWidget(box)

    def included(self) -> set:
        return {key for cb, key in self.boxes if not cb.isChecked()}


class CandidateRefsDialog(QDialog):
    """K3 yakalama ağı: "Ek atfı olabilir — bu dilekçenin eki mi?". Varsayılan İŞARETSİZ = ek sayılmaz; işaretlenenler
    bu dilekçenin eki sayılır. Öğede isteğe bağlı ``oneri`` (True ise önceden işaretli), ``yz_karar``, ``gerekce``,
    ``guven`` alanları yerel yapay zekâ ön-işaretlemesidir (Y3); satırın altında kısa metin olarak gösterilir.
    Yoksa/boşsa yok sayılır."""

    def __init__(self, ctx: dict, parent: Optional[QWidget] = None) -> None:
        from PyQt6.QtWidgets import QCheckBox, QScrollArea

        super().__init__(parent)
        self.setWindowTitle("Ek atfı olabilecek ifadeler")
        self.setModal(True)
        self.resize(640, 380)
        lay = QVBoxLayout(self)
        q = QLabel(Q_CANDIDATE_TEXT)
        q.setWordWrap(True)
        q.setObjectName("sectionTitle")
        lay.addWidget(q)
        hint = QLabel("İşaretlediğiniz ifadeler bu dilekçenin eki sayılır ve numaralandırma buna göre yapılır. "
                      "İşaretsiz bıraktığınız ifadeler ek sayılmaz.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        _yz_notu(lay, ctx, any(yz_satiri(it) for it in ctx.get("items", [])))
        body = QWidget()
        bl = QVBoxLayout(body)
        self.boxes: list[tuple[object, tuple[int, int]]] = []
        for it in ctx.get("items", []):
            ctxt = " ".join(str(it.get("context", "")).split())
            ifade = " ".join(str(it.get("ifade", "")).split())
            etiket = f"{it['label']}" + (f" (“{ifade}”)" if ifade else "")
            cb = QCheckBox(f"{etiket} bu dilekçenin eki — “{ctxt[:150]}{'…' if len(ctxt) > 150 else ''}”")
            cb.setChecked(bool(it.get("oneri")))   # yapay zekâ "bu dilekçenin eki" derse önceden işaretli
            cb.setStyleSheet("QCheckBox { padding: 4px 0; }")
            bl.addWidget(cb)
            yz = yz_satiri(it)
            if yz:
                cb.setToolTip(yz)
                lbl = QLabel(yz)
                lbl.setObjectName("muted")
                lbl.setWordWrap(True)
                lbl.setContentsMargins(24, 0, 0, 4)
                bl.addWidget(lbl)
            self.boxes.append((cb, tuple(it["key"])))
        bl.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(body)
        lay.addWidget(sc, 1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Tamam")
        box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        box.accepted.connect(self.accept)
        lay.addWidget(box)

    def included(self) -> set:
        return {key for cb, key in self.boxes if cb.isChecked()}


class DelilEkDialog(QDialog):
    """"Delil N" ile "Ek N" aynı dilekçede: iki ayrı numara dizisi mi, tek dizi mi? Analizden sonra BİR KEZ sorulur.
    ``secim``: "ayri" | "tek" | None (pencere kapatıldı = cevap yok; Delil ifadeleri aday olarak sorulmaya devam eder)."""

    def __init__(self, ctx: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Delil ve Ek numaraları")
        self.setModal(True)
        self.resize(560, 340)
        self.secim: Optional[str] = None
        lay = QVBoxLayout(self)
        q = QLabel(str(ctx.get("question", "")))
        q.setWordWrap(True)
        q.setObjectName("sectionTitle")
        lay.addWidget(q)
        n = QLabel("Cevap vermeden kapatırsanız Delil ifadeleri “Ek atfı olabilir” sorusunda ayrıca sorulur. "
                   "Numaralar hiçbir durumda otomatik değiştirilmez; numara düzeltmesini ayrıca onaylarsınız.")
        n.setObjectName("muted")
        n.setWordWrap(True)
        lay.addWidget(n)
        lay.addStretch(1)
        # "İki ayrı dizi" seçilirse ne olacağı seçimden ÖNCE açıkça söylenir (Delil belgeleri pakete girmez)
        self.ayri_uyari = QLabel(str(ctx.get("ayri_uyari", "")))
        self.ayri_uyari.setObjectName("delilAyriUyari")
        self.ayri_uyari.setWordWrap(True)
        self.ayri_uyari.setVisible(bool(self.ayri_uyari.text()))
        lay.addWidget(self.ayri_uyari)
        row = QHBoxLayout()
        row.addStretch(1)
        self.buttons: dict[str, QPushButton] = {}
        for o in ctx.get("secenekler", []):
            deger, etiket = o["deger"], o["etiket"]
            b = QPushButton(etiket)
            if deger == "ayri":
                b.setObjectName("primary")
            b.clicked.connect(lambda _=False, d=deger: self._sec(d))
            row.addWidget(b)
            self.buttons[deger] = b
        lay.addLayout(row)

    def _sec(self, deger: str) -> None:
        self.secim = deger
        self.accept()


def ask_delil_ek(ctx: dict, parent: Optional[QWidget] = None) -> Optional[str]:
    dlg = DelilEkDialog(ctx, parent)
    dlg.exec()
    return dlg.secim


def ask_devam(ctx: dict, parent: Optional[QWidget] = None) -> Optional[bool]:
    """P1/S25: "Bu dilekçede ekler EK-k'dan başlıyor; önceki dilekçenin devamı mı?" True = Evet (ayar k-1), False = Hayır."""
    k = ctx.get("ilk_no", 0)
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Ek Numaralandırması Sürüyor mu?")
    box.setText(ctx["question"])
    box.setInformativeText(
        f"Evet: ekler EK-{k}'dan başlar; EK-1…EK-{k - 1} eksik sayılmaz ve 1'den yeniden numaralandırma önerilmez. "
        "Ayarı sol paneldeki “Önceki dilekçenin son ek no” alanından da değiştirebilirsiniz.\n"
        "Hayır: numaralar 1'den başlamalıymış gibi denetlenir (eksik numaralar ve yeniden numaralandırma önerilir).")
    evet = box.addButton(f"Evet, son ek no {k - 1} olsun", QMessageBox.ButtonRole.YesRole)
    box.addButton("Hayır", QMessageBox.ButtonRole.NoRole)
    box.setDefaultButton(evet)
    box.exec()
    return box.clickedButton() is evet


def ask_suggestions(ctx: dict, parent: Optional[QWidget] = None) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Numaralı ek atfı bulunamadı")
    box.setText(Q_SUGGEST_TEXT)
    box.setInformativeText("\n".join(f"• {a.title}" for a in ctx.get("annexes", []))
                           + "\n\nHayır derseniz ekleri daha sonra açıkta kalan belgelerden kendiniz seçebilirsiniz.")
    yes = box.addButton("Evet, ek olarak kabul et", QMessageBox.ButtonRole.YesRole)
    box.addButton("Hayır", QMessageBox.ButtonRole.NoRole)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


def ask_move(ctx: dict, parent: Optional[QWidget] = None) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Belgeyi Taşı")
    box.setText(ctx["question"])
    box.setInformativeText("Evet derseniz belge eski ekinden çıkarılır ve o ekteki sıra yeniden numaralanır.")
    yes = box.addButton("Evet, taşı", QMessageBox.ButtonRole.YesRole)
    box.addButton("Vazgeç", QMessageBox.ButtonRole.NoRole)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


def default_answer_dialog(kind: str, ctx: dict, parent: Optional[QWidget] = None):
    if kind == Q_MOVE:
        return ask_move(ctx, parent)
    if kind == Q_FOREIGN:
        dlg = ForeignRefsDialog(ctx, parent)
        dlg.exec()
        return dlg.included() or True  # boş küme: hepsi başka belgenin eki
    if kind == Q_DELIL_EK:
        return ask_delil_ek(ctx, parent)   # "ayri" | "tek" | None (cevap yok)
    if kind == Q_DEVAM:
        return ask_devam(ctx, parent)   # True (evet) | False (hayır)
    if kind == Q_CANDIDATE:
        dlg = CandidateRefsDialog(ctx, parent)
        dlg.exec()
        return dlg.included()   # boş küme: hiçbiri ek sayılmaz (varsayılan)
    if kind == Q_SUGGEST:
        return ask_suggestions(ctx, parent)
    if kind == Q_NUMBERING:
        return NumberingDialog(ctx, parent).exec() == QDialog.DialogCode.Accepted
    if kind == Q_TABLE:
        return ask_table(ctx, parent)
    return False


class NewAnnexDialog(QDialog):
    def __init__(self, filename: str, title: str, number: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Yeni Ek Olarak Dahil Et")
        self.setModal(True)
        self.resize(480, 220)
        lay = QVBoxLayout(self)
        info = QLabel(f"“{filename}” dosyası dilekçeye <b>EK-{number}</b> olarak eklenecek.")
        info.setWordWrap(True)
        lay.addWidget(info)
        form = QFormLayout()
        self.title_edit = QLineEdit(title)
        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("Örn. Taraflar arasındaki ödeme borcunun varlığı")
        form.addRow("Ek başlığı (belge niteliği):", self.title_edit)
        form.addRow("İspat konusu:", self.subject_edit)
        lay.addLayout(form)
        note = QLabel("Ek, dilekçe sonundaki ekler tablosuna eklenir. Dilekçe metninde bu eke atıf yapmak "
                      "isterseniz metne kendiniz ekleyin.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Dahil Et")
        box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def values(self) -> tuple[str, str]:
        return self.title_edit.text().strip(), self.subject_edit.text().strip()


class ExportSummaryDialog(QDialog):
    def __init__(self, res: ExportResult, out_dir: Path, petition: Optional[Path] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ek Dosyaları Hazır")
        self.setModal(True)
        self.resize(720, 440)
        self.out_dir = Path(out_dir)
        lay = QVBoxLayout(self)
        files = ([res.merged_pdf] if res.merged_pdf else []) + list(res.separate_files)
        dilekce_pdf = getattr(res, "petition_pdf", None)    # 12.11: UYAP paketinde ayrı dilekçe dosyası
        h = QLabel(f"{len(files) + (1 if dilekce_pdf else 0)} dosya oluşturuldu — toplam {res.total_pages} sayfa")
        h.setObjectName("sectionTitle")
        lay.addWidget(h)
        if res.packed_files:
            lines = []
            for pf in res.packed_files:
                comp = ", ".join(pf.compression) if pf.compression else "sıkıştırma yok"
                size = f"{pf.size_mb:.1f}".replace(".", ",")
                lines.append(f"• {pf.path.name} — {', '.join(pf.contents)} — {size} MB — {comp}")
        else:
            lines = [f"• {Path(f).name}" for f in files]
        if dilekce_pdf:
            try:
                dsize = f"{Path(dilekce_pdf).stat().st_size / 1_000_000:.1f}".replace(".", ",")
            except OSError:
                dsize = "?"
            lines.append(f"• {Path(dilekce_pdf).name} — dilekçe (ayrı dosya) — {dsize} MB")
        if petition:
            lines.append(f"• Güncel dilekçe: {Path(petition).name}")
        txt = QTextEdit()
        txt.setReadOnly(True)
        body = "\n".join(lines)
        if res.oversized_files:
            body += "\n\nUYAP boyut sınırını aşan dosyalar (küçültmeye rağmen):\n" + \
                "\n".join(f"  ! {Path(f).name}" for f in res.oversized_files)
        if res.warnings:
            body += "\n\nUyarılar:\n" + "\n".join(f"  - {w}" for w in res.warnings)
        txt.setPlainText(body)
        lay.addWidget(txt, 1)
        row = QHBoxLayout()
        op = QPushButton("Klasörü Aç")
        op.setObjectName("primary")
        op.clicked.connect(self.open_folder)
        cl = QPushButton("Kapat")
        cl.clicked.connect(self.accept)
        row.addStretch(1)
        row.addWidget(op)
        row.addWidget(cl)
        lay.addLayout(row)

    def open_folder(self) -> None:
        sistem.klasoru_ac(self.out_dir)  # Windows: os.startfile (AYNEN); Mac: open
