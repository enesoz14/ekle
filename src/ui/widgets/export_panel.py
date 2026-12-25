"""Çıktı kartı: çıktı türü (açıklamalı seçenekler), kayıt yeri ve 'Ek Dosyalarını Oluştur'."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
    QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

from src import features, sysinfo
from src.ai_local import model_secimi, ollama_client
from src.models.schemas import ExportMode
from src.ui.widgets.common import InfoIcon, tip_html

LONG_MINUTES = 30   # bunu aşan tahminde "uzun sürebilir" notu gösterilir

# --------------------------------------------------------------------------- "Çeviri ve analiz" ayarı (D7k)
KALITE_SECHENEKLERI = (
    (model_secimi.TERCIH_OTOMATIK, "Otomatik (önerilen)"),
    (model_secimi.TERCIH_HIZLI, "Hızlı"),
    (model_secimi.TERCIH_YUKSEK, "Yüksek kalite"),
)
KALITE_IPUCU = ("Hızlı: daha az bellek, daha kısa süre. Yüksek kalite: güçlü bilgisayarlar için, daha doğru "
                "çeviri ve eşleştirme. Otomatik: bilgisayarınıza göre seçilir.")
KALITE_YUKSEK_GEREKCE = "Bu bilgisayarda yüksek kalite için bellek yeterli değil."
HIZLI_MOD_NOTU = "Bu bilgisayarda hızlı modda çalışılıyor."
KALITE_IPUCU_ANALIZ = ("Hızlı: daha az bellek, daha kısa süre. Yüksek kalite: güçlü bilgisayarlar için, daha "
                       "isabetli eşleştirme. Otomatik: bilgisayarınıza göre seçilir.")
AYAR_ANAHTARI = "ceviri_kalite"     # QSettings("EKLE", "EKLE") anahtarı

MODE_TEXT = {
    ExportMode.SINGLE_MERGED: "Tek PDF dosyası",
    ExportMode.SEPARATE_FOLDER: "Her ek ayrı PDF dosyası",
    ExportMode.BOTH: "İkisi birden",
    ExportMode.UYAP_PACKED: "UYAP (5 Belge - 10 MB)",
}

MODE_HELP = {
    ExportMode.SINGLE_MERGED: (
        "Tek PDF dosyası",
        "Bütün ekler sırayla tek bir PDF'te birleşir. En başta, tıklayınca ilgili eke giden bir "
        "ekler listesi; her ekin önünde 'EK-1', 'EK-2' yazan bir ayırıcı sayfa bulunur.<br><br>"
        "<b>Ne zaman?</b> Ekleri mahkemeye ya da müvekkile tek dosya olarak göndermek istediğinizde."),
    ExportMode.SEPARATE_FOLDER: (
        "Her ek ayrı PDF dosyası",
        "Her ek kendi PDF dosyası olarak, sıralı adlarla bir klasöre kaydedilir: "
        "<i>EK-1_Sozlesme.pdf, EK-2_Ihtarname.pdf…</i><br><br>"
        "<b>Ne zaman?</b> Ekleri UYAP'a tek tek yükleyecekseniz."),
    ExportMode.BOTH: (
        "İkisi birden",
        "Hem tek PDF'i hem de ayrı dosyaları hazırlar. Ayrıca dosyaları, UYAP'ın kabul ettiği "
        "boyuta sığacak şekilde küçültür (taranmış belgelerde görüntü kalitesi bir miktar düşebilir).<br><br>"
        "<b>Ne zaman?</b> Hangisini kullanacağınızdan emin değilseniz ya da dosyalar büyükse."),
    ExportMode.UYAP_PACKED: (
        "UYAP (5 Belge - 10 MB)",
        "UYAP en fazla 5 belge kabul eder ve her belge 10 MB'ın altında olmalıdır. Bu seçenekte ekler, "
        "sırası bozulmadan en fazla 5 dosyada birleştirilir; her dosya 10 MB'ın altında kalır. "
        "Dosyalara sığıyorsa görüntüler hiç sıkıştırılmaz.<br><br>"
        "Örnek: EK-1 (9 MB) 1. dosya, EK-2 (8 MB) 2. dosya olur; EK-5, 6, 7 ve 8 küçükse tek dosyada birleşir. "
        "EK-1 25 MB ise 'EK-1 (1. Bölüm)', 'EK-1 (2. Bölüm)' ve 'EK-1 (3. Bölüm)' olarak sayfa sınırından parçalara bölünür.<br><br>"
        "Yine de 5 dosyaya sığmazsa görüntü kalitesi, en büyük eklerden başlayarak en az düzeyde ve kademeli "
        "düşürülür. Dosyalar, UYAP'a yükleme sırasıyla numaralanır (1_..., 2_...) ve alt klasör açılmadan "
        "doğrudan seçtiğiniz klasöre yazılır; dilekçeyi de eklemeyi seçerseniz o da ayrı dosya olarak aynı klasöre "
        "konur.<br><br>"
        "<b>Ne zaman?</b> Ekleri doğrudan UYAP'a yükleyecekseniz."),
}


# Dilekçe onay kutusu: metin çıktı türüne göre değişir (kısa tutulur; 350 px sağ kaydırma alanında yatay taşma
# olmasın — test_gorsel_kontrol). Ayrıntı bilgi simgesinde.
PETITION_TEXT_MERGED = "Dilekçeyi PDF'in başına ekle"
PETITION_TEXT_FOLDER = "Dilekçeyi de çıktı klasörüne ekle"
PETITION_HELP_MERGED = (
    "Dilekçeyi başa ekle",
    "İşaretliyse dilekçe, tek PDF'in en başına eklenir; dilekçedeki <i>EK-1</i>, <i>EK-2</i> atıflarına "
    "tıklayınca ilgili ekin ilk sayfasına gidilir. Ekler fihristi ve yer imleri buna göre kayar.<br><br>"
    "UYAP'ta dilekçe ayrı yüklendiği için bu seçenek varsayılan olarak kapalıdır. Yalnız <b>tek PDF</b> "
    "çıktısında geçerlidir; ayrı dosyalara dilekçe eklenmez. Dilekçe bu bilgisayarda PDF'e çevrilir "
    "(Word veya LibreOffice gerekir; UDF dilekçe çevrilemez).")
PETITION_HELP_FOLDER = (
    "Dilekçeyi çıktı klasörüne ekle",
    "İşaretliyse dilekçe PDF'e çevrilir ve ekler ile aynı klasöre <b>ayrı bir dosya</b> olarak yazılır "
    "(<i>Dilekce.pdf</i>). UYAP'ta dilekçe ayrı yüklendiği için 5 ek dosyası sınırına katılmaz; 10 MB'ı aşarsa "
    "küçültülür. Dilekçe bu bilgisayarda PDF'e çevrilir (Word veya LibreOffice gerekir; UDF dilekçe çevrilemez).")


class _DurumEtiketi(QLabel):
    """Düğmenin altındaki durum satırı; sıkışık görünümde boşken yer tutmaz."""

    sikisik = False

    def setText(self, metin: str) -> None:  # noqa: N802
        super().setText(metin)
        self.tazele()

    def tazele(self) -> None:
        gorunur = bool(self.text()) or not self.sikisik
        if self.parent() is not None:
            self.setVisible(gorunur)


class _Option(QFrame):
    def __init__(self, mode: ExportMode, group: QButtonGroup) -> None:
        super().__init__()
        self.setObjectName("option")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 10, 8)
        lay.setSpacing(8)
        self.radio = QRadioButton(MODE_TEXT[mode])
        group.addButton(self.radio)
        lay.addWidget(self.radio, 1)
        lay.addWidget(InfoIcon(*MODE_HELP[mode]))
        self.radio.toggled.connect(self._sync)

    def _sync(self, on: bool) -> None:
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self.radio.setChecked(True)
        super().mousePressEvent(e)


class ExportPanel(QFrame):
    exportClicked = pyqtSignal()
    outputDirChanged = pyqtSignal(object)
    translateToggled = pyqtSignal(bool)
    petitionToggled = pyqtSignal(bool)
    libreofficeKurIstegi = pyqtSignal()    # "LibreOffice'i kur…" düğmesi (dilekçe PDF'e çevrilemiyorsa görünür)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        t = QLabel("Ek dosyaları")
        t.setObjectName("sectionTitle")
        lay.addWidget(t)

        group = QButtonGroup(self)
        self.radios: dict[ExportMode, QRadioButton] = {}
        for mode in MODE_TEXT:
            opt = _Option(mode, group)
            self.radios[mode] = opt.radio
            lay.addWidget(opt)
        self.radios[ExportMode.SINGLE_MERGED].setChecked(True)

        trow = QHBoxLayout()
        trow.setSpacing(6)
        self.translate_check = QCheckBox("Yabancı belgeler Türkçeye çevrilsin")
        self.translate_check.setChecked(True)
        self.translate_check.toggled.connect(self.translateToggled)
        trow.addWidget(self.translate_check, 1)
        self._translate_icon = InfoIcon(
            "Çeviri",
            "İşaretliyse yabancı dildeki belgeler bu bilgisayarda Türkçeye çevrilir; her belgenin önce Türkçe "
            "çevirisi, hemen arkasından orijinali gelir (damga: <i>EK-3 Belge No. 1 TR</i> / <i>Orijinal</i>).<br><br>"
            "İşaretsizse belgeler çevrilmeden, yalnız orijinaliyle eklenir (damga: <i>EK-3</i>). Çeviri en uzun "
            "süren adımdır; gerekmiyorsa kapatmak işlemi hızlandırır.<br><br>"
            "Bazı belgeleri çevirip bazılarını çevirmemek için eşleşme listesindeki <b>Çevir</b> sütununu kullanın.")
        trow.addWidget(self._translate_icon)
        self._ceviri_acik = features.yerel_ceviri_etkin()
        if not self._ceviri_acik:
            # Yerel çeviri bu sürümde askıda: kutu işaretlenemez (gizli), işaret kapalı.
            self.translate_check.setChecked(False)
            self.translate_check.setEnabled(False)
            self.translate_check.setVisible(False)
            self._translate_icon.setVisible(False)
        lay.addLayout(trow)

        # "Çeviri ve analiz" tercihi: otomatik / hızlı / yüksek kalite (D7k). Model adı kullanıcıya GÖSTERİLMEZ.
        krow = QHBoxLayout()
        krow.setSpacing(6)
        klab = QLabel("Çeviri ve analiz:" if self._ceviri_acik else "Analiz kalitesi:")
        klab.setObjectName("muted")
        krow.addWidget(klab)
        self.kalite_combo = QComboBox()
        for tercih, etiket in KALITE_SECHENEKLERI:
            self.kalite_combo.addItem(etiket, tercih)
        # B3: uygunluk kurulumda SORULMAZ (donanım sorgusu arayüzü donduruyordu); varsayılan olarak seçenek etkin ve
        # ipucu ek gerekçesiz. Gerçek denetim olay döngüsüne ertelenir (aşağıdaki _erteleme_denetimleri).
        self._yuksek_kalite_uygun = True
        krow.addWidget(self.kalite_combo)
        self._kalite_info = InfoIcon("Çeviri ve analiz" if self._ceviri_acik else "Analiz kalitesi",
                                     KALITE_IPUCU if self._ceviri_acik else KALITE_IPUCU_ANALIZ)
        krow.addWidget(self._kalite_info)
        krow.addStretch(1)
        lay.addLayout(krow)
        self.kalite_not = QLabel(HIZLI_MOD_NOTU)
        self.kalite_not.setObjectName("muted")
        self.kalite_not.setWordWrap(True)
        self.kalite_not.setVisible(False)
        lay.addWidget(self.kalite_not)
        self._kalite_yukle()                                  # kaydedilmiş tercih (QSettings)
        self.kalite_combo.currentIndexChanged.connect(self._kalite_degisti)

        # S27 (P3): dilekçeyi birleşik PDF'in başına ekle ve EK-N atıflarını eklere bağla. VARSAYILAN KAPALI.
        prow = QHBoxLayout()
        prow.setSpacing(6)
        # Kısa metin: uzun metin paneli 420 px'e zorlayıp sağ kaydırma alanında yatay taşma yapıyordu (12.11 tam paket,
        # test_gorsel_kontrol). Ayrıntı (EK-N atıflarının eklere bağlanması) yanındaki bilgi simgesinde.
        self.petition_check = QCheckBox(PETITION_TEXT_MERGED)
        self.petition_check.setChecked(False)
        self.petition_check.toggled.connect(self.petitionToggled)
        prow.addWidget(self.petition_check, 1)
        self._petition_info = InfoIcon(*PETITION_HELP_MERGED)
        prow.addWidget(self._petition_info)
        # Seçili çıktı türüne göre kutu metni/ipucu değişir (tek PDF: başa eklenir; UYAP paketi: klasöre ayrı dosya).
        for r in self.radios.values():
            r.toggled.connect(lambda _=None: self._petition_metnini_guncelle())
        self._petition_neden = ""          # uygun değilken gösterilen neden (ipucunu ezmemek için saklanır)
        lay.addLayout(prow)
        self.petition_not = QLabel("")
        self.petition_not.setObjectName("muted")
        self.petition_not.setWordWrap(True)
        self.petition_not.setVisible(False)
        lay.addWidget(self.petition_not)
        # Word de LibreOffice de yoksa dilekçe seçeneği kapalıdır; kullanıcı kutuyu işaretleyemediğinden kurulum
        # önerisine bu düğmeyle ulaşılır (otomatik öneri oturum başına bir kez sorulur).
        self.libreoffice_btn = QPushButton("LibreOffice'i kur…")
        self.libreoffice_btn.setObjectName("soft")
        self.libreoffice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.libreoffice_btn.setVisible(False)
        self.libreoffice_btn.clicked.connect(self.libreofficeKurIstegi)
        lay.addWidget(self.libreoffice_btn)

        irow = QHBoxLayout()
        irow.setSpacing(6)
        self.translate_info = QLabel("")
        self.translate_info.setObjectName("muted")
        self.translate_info.setWordWrap(True)
        irow.addWidget(self.translate_info, 1)
        self._sure_icon = InfoIcon(
            "Tahmini süre",
            "Tahmin, bu bilgisayarda ölçülen çeviri hızına göre yapılır; ilk çeviriden sonra daha isabetli olur.")
        irow.addWidget(self._sure_icon, 0, Qt.AlignmentFlag.AlignTop)
        if not self._ceviri_acik:
            self._sure_icon.setVisible(False)
            self.translate_info.setToolTip(features.YEREL_CEVIRI_YOK_IPUCU)
        lay.addLayout(irow)

        cap = QLabel("Kaydedilecek yer")
        cap.setObjectName("muted")
        lay.addWidget(cap)
        row = QHBoxLayout()
        self.out_edit = QLineEdit()
        self.out_edit.setReadOnly(True)
        self.out_edit.setPlaceholderText("Dilekçenin bulunduğu klasör")
        b = QPushButton("Değiştir")
        b.clicked.connect(self._pick)
        row.addWidget(self.out_edit, 1)
        row.addWidget(b)
        lay.addLayout(row)

        # KUSUR-6a (D4): “Ek Dosyalarını Oluştur” düğmesi (ve ilerleme/durum satırı) sağ panelin kaydırma alanının
        # DIŞINDA duran sabit alt şeride taşındı. Şerit panele değil pencereye eklenir (`export_panel.footer`),
        # böylece 1280×720'de içerik kaydırılsa bile düğme kaydırmadan görünür kalır.
        self.footer = QWidget()
        self.footer.setObjectName("export_footer")
        fl = QVBoxLayout(self.footer)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)
        self.btn = QPushButton("Ek Dosyalarını Oluştur")
        self.btn.setObjectName("primary")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setEnabled(False)
        self.btn.setToolTip(
            "Gerekirse yabancı dildeki belgeleri çevirir, her sayfaya kırmızı ek damgasını "
            "basar ve seçtiğiniz türde PDF dosyalarını oluşturur." if self._ceviri_acik else
            "Her sayfaya kırmızı ek damgasını basar ve seçtiğiniz türde PDF dosyalarını oluşturur.")
        self.btn.clicked.connect(self.exportClicked)
        fl.addWidget(self.btn)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.bar.setTextVisible(False)
        fl.addWidget(self.bar)
        self.status = _DurumEtiketi("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        fl.addWidget(self.status)

        # B3: donanım/Ollama sorguları (uygunluk denetimi, hızlı mod notu) kurulumda değil olay döngüsünde yapılır;
        # böylece panel kurulurken arayüz donmaz (Ollama kapalıyken ~2,6 sn gecikme vardı).
        QTimer.singleShot(0, self._erteleme_denetimleri)

    def sikisik_ayarla(self, sikisik: bool) -> None:
        """Orta boy pencerede boş durum satırı gizlenir (yer önizlemeye kalır)."""
        self.status.sikisik = bool(sikisik)
        self.status.tazele()

    # ------------------------------------------------------------------ "Çeviri ve analiz" ayarı (D7k)
    def kalite(self) -> str:
        """Seçili tercih: ``otomatik`` / ``hizli`` / ``yuksek``."""
        veri = self.kalite_combo.currentData()
        return str(veri) if veri else model_secimi.TERCIH_OTOMATIK

    def _yuksek_kalite_uygun_mu(self) -> bool:
        """'Yüksek kalite' bu bilgisayarda izinli mi (model_secimi kısıtı). Bilinmiyorsa engellenmez."""
        try:
            return bool(model_secimi.yuksek_kalite_uygun(sysinfo.hardware_profile()))
        except Exception:  # noqa: BLE001 - donanım okunamazsa kullanıcı engellenmez
            return True

    def _secenegi_pasif_yap(self, tercih: str) -> None:
        """Açılır listedeki bir seçeneği pasif (seçilemez) yapar."""
        i = self.kalite_combo.findData(tercih)
        if i < 0:
            return
        try:
            oge = self.kalite_combo.model().item(i)
            if oge is not None:
                oge.setEnabled(False)
        except Exception:  # noqa: BLE001 - beklenmedik model türünde sessiz geç
            pass

    def _secenegi_etkin_yap(self, tercih: str) -> None:
        """Açılır listedeki bir seçeneği yeniden seçilebilir yapar (ertelenmiş denetim sonucu uygun çıkarsa)."""
        i = self.kalite_combo.findData(tercih)
        if i < 0:
            return
        try:
            oge = self.kalite_combo.model().item(i)
            if oge is not None:
                oge.setEnabled(True)
        except Exception:  # noqa: BLE001 - beklenmedik model türünde sessiz geç
            pass

    # ------------------------------------------------------------------ B3: kurulumdan SONRA yapılan denetimler
    def _erteleme_denetimleri(self) -> None:
        """Kurulumda değil OLAY DÖNGÜSÜNDE yapılan denetimler (B3).

        Panel kurulurken `hardware_profile` + `list_models` çağrıları arayüz iş parçacığını donduruyordu
        (Ollama kapalıyken ~2,6 sn). Bu yüzden uygunluk denetimi ve hızlı mod notu `QTimer.singleShot(0, ...)`
        ile buraya ertelenir; pencere önce görünür, sorgular sonra yapılır. Hatalar arayüzü kırmaz."""
        try:
            self._yuksek_kalite_denetle()
        except Exception:  # noqa: BLE001 - denetim başarısızsa seçenekler varsayılan durumda kalır
            pass
        try:
            self._hizli_mod_notunu_guncelle()
        except Exception:  # noqa: BLE001 - not tazelenemezse görünür kalmaz
            pass

    def _yuksek_kalite_denetle(self) -> None:
        """'Yüksek kalite' bu bilgisayara uygun mu (ertelenmiş gerçek denetim). Uygun değilse seçenek pasif olur,
        ipucuna gerekçe eklenir; seçili tercih 'yüksek kalite' ise otomatiğe düşürülür."""
        uygun = self._yuksek_kalite_uygun_mu()
        self._yuksek_kalite_uygun = uygun
        try:
            self._kalite_info.setToolTip(
                tip_html("Çeviri ve analiz", KALITE_IPUCU + ("" if uygun else "<br><br>" + KALITE_YUKSEK_GEREKCE)))
        except Exception:  # noqa: BLE001 - ipucu güncellenemezse sessiz geç
            pass
        if uygun:
            self._secenegi_etkin_yap(model_secimi.TERCIH_YUKSEK)
            return
        self._secenegi_pasif_yap(model_secimi.TERCIH_YUKSEK)
        if self.kalite() == model_secimi.TERCIH_YUKSEK:
            tercih = self._kalite_uygula(model_secimi.TERCIH_OTOMATIK, kaydet=True, notu_tazele=False)
            i = self.kalite_combo.findData(tercih)
            self.kalite_combo.blockSignals(True)
            self.kalite_combo.setCurrentIndex(i if i >= 0 else 0)
            self.kalite_combo.blockSignals(False)

    def _kalite_yukle(self) -> None:
        """Kaydedilmiş tercihi okur (``QSettings("EKLE", "EKLE")``) ve uygular; yoksa 'Otomatik' kalır."""
        tercih = model_secimi.TERCIH_OTOMATIK
        try:
            deger = QSettings("EKLE", "EKLE").value(AYAR_ANAHTARI)
            if isinstance(deger, str) and deger.strip():
                tercih = deger.strip()
        except Exception:  # noqa: BLE001 - ayar okunamazsa varsayılan
            tercih = model_secimi.TERCIH_OTOMATIK
        # B3: kurulum anında donanım uygunluğu HENÜZ bilinmiyor (ertelenmiş denetim), bu yüzden kayıtlı "yüksek kalite"
        # tercihi burada geri alınmaz; uygun değilse `_yuksek_kalite_denetle` otomatiğe düşürür. Hızlı mod notu da
        # olay döngüsünde (ertelenmiş denetimde) tazelenir — `aktif_model_secimi` Ollama/donanım sorgusu yapıyor.
        tercih = self._kalite_uygula(tercih, kaydet=False, notu_tazele=False)
        i = self.kalite_combo.findData(tercih)
        self.kalite_combo.blockSignals(True)
        self.kalite_combo.setCurrentIndex(i if i >= 0 else 0)
        self.kalite_combo.blockSignals(False)

    def _kalite_degisti(self, _index: int = 0) -> None:
        self._kalite_uygula(self.kalite(), kaydet=True)

    def _kalite_uygula(self, tercih: str, kaydet: bool = True, notu_tazele: bool = True) -> str:
        """Tercihi çeviri/analiz katmanına bildirir, gerekirse kaydeder ve hızlı mod notunu tazeler.

        Dönen değer normalleştirilmiş tercihtir (geçersiz değer 'otomatik'e düşer). ``notu_tazele=False`` ile
        hızlı mod notu tazelenmez (kurulumda model seçimi sorgulanmasın — B3)."""
        try:
            ollama_client.set_ceviri_kalite(tercih)
            tercih = ollama_client.ceviri_kalite()
        except Exception:  # noqa: BLE001 - ayar uygulanamazsa arayüz kırılmaz
            pass
        if kaydet:
            try:
                QSettings("EKLE", "EKLE").setValue(AYAR_ANAHTARI, tercih)
            except Exception:  # noqa: BLE001 - kaydedilemezse sessiz geç
                pass
        if notu_tazele:
            self._hizli_mod_notunu_guncelle()
        return tercih

    def _hizli_mod_notunu_guncelle(self) -> None:
        """Küçük (hızlı) model etkinse yabancı belge kutusunun altında küçük gri not görünür."""
        try:
            hizli = bool(ollama_client.aktif_model_secimi().hizli_mod)
        except Exception:  # noqa: BLE001 - seçim yapılamazsa not gösterilmez
            hizli = False
        self.kalite_not.setVisible(hizli)

    def _petition_metnini_guncelle(self) -> None:
        """Dilekçe kutusunun metnini ve ipucunu seçili çıktı türüne göre ayarlar."""
        klasor = self.mode() == ExportMode.UYAP_PACKED
        self.petition_check.setText(PETITION_TEXT_FOLDER if klasor else PETITION_TEXT_MERGED)
        self._petition_info.setToolTip(tip_html(*(PETITION_HELP_FOLDER if klasor else PETITION_HELP_MERGED)))
        if not self._petition_neden:
            self.petition_check.setToolTip(
                "Dilekçe PDF'e çevrilip çıktı klasörüne ayrı dosya olarak yazılır." if klasor else
                "Dilekçe tek PDF'in başına eklenir; EK-N atıfları ilgili eke bağlanır.")

    def set_libreoffice_kur_gorunur(self, gorunur: bool) -> None:
        self.libreoffice_btn.setVisible(bool(gorunur))

    def set_petition_option(self, uygun: bool, neden: str = "", mesgul: bool = False) -> None:
        """Dilekçe seçeneğinin kullanılabilirliği. Uygun değilse kutu gri ve işaretsiz, nedeni yazılır."""
        self.petition_check.setEnabled(bool(uygun) and not mesgul)
        if not uygun and self.petition_check.isChecked():
            self.petition_check.setChecked(False)            # toggled -> petitionToggled(False)
        self._petition_neden = "" if uygun else (neden or "")
        self.petition_not.setText("" if uygun else neden)
        self.petition_not.setVisible(not uygun and bool(neden))
        if uygun or not neden:
            self._petition_neden = ""
            self._petition_metnini_guncelle()
        else:
            self.petition_check.setToolTip(neden)

    def mode(self) -> ExportMode:
        for m, r in self.radios.items():
            if r.isChecked():
                return m
        return ExportMode.SINGLE_MERGED

    def set_translation_info(self, n_docs: int, pages: int, minutes: int, n_foreign: int, n_skipped: int,
                             measured: bool = True, memory_warning: Optional[str] = None,
                             n_ready: int = 0) -> None:
        """'4 yabancı belge (23 sayfa) çevrilecek · bu bilgisayarda tahmini ~16 dk'. Ölçüm yokken '(yaklaşık)'
        eklenir; 30 dk'yı aşarsa uzun sürebileceği belirtilir. ``memory_warning`` verilmezse (None) boş belleğe
        göre uyarı metni kendiliğinden eklenir (src/sysinfo.py: memory_pressure_warning)."""
        if not self._ceviri_acik:
            # Yerel çeviri askıda: kısa, görünür bilgi satırı (teknik ifade/model adı yok).
            # ``n_foreign``: çevirisi olmayan yabancı belgeler; ``n_ready``: Türkçe çevirisi hazır olanlar.
            parcalar = []
            if n_foreign:
                parcalar.append(features.yabanci_belge_bilgisi(n_foreign))
            if n_ready:
                parcalar.append(f"{n_ready} belgenin Türkçe çevirisi hazır; çıktıya çeviri + orijinal "
                                "olarak eklenir.")
            self.translate_info.setText(" ".join(parcalar) if parcalar else "Yabancı dilde belge yok.")
            return
        if n_foreign == 0:
            text = "Yabancı dilde belge yok."
        elif n_docs == 0:
            text = (f"{n_foreign} yabancı belge çevrilmeden eklenecek." if n_skipped
                    else "Yabancı belgelerin çevirisi hazır.")
        else:
            text = (f"{n_docs} yabancı belge ({pages} sayfa) çevrilecek · bu bilgisayarda tahmini "
                    f"~{sysinfo.format_minutes(minutes)}" + ("" if measured else " (yaklaşık)"))
            if minutes > LONG_MINUTES:
                text += " · uzun sürebilir; gerekmeyen belgelerin çevirisini kapatabilirsiniz"
            if n_skipped:
                text += f" · {n_skipped} belge çevrilmeden eklenecek"
            if memory_warning is None:      # çağıran vermediyse boş belleğe kendimiz bakalım
                try:
                    memory_warning = sysinfo.memory_pressure_warning()
                except Exception:  # noqa: BLE001 — uyarı yüzünden arayüz kırılmaz
                    memory_warning = ""
            if memory_warning:
                text += f" · {memory_warning}"
        self.translate_info.setText(text)

    def set_output_dir(self, p: Optional[Path]) -> None:
        self.out_edit.setText(str(p) if p else "")
        self.out_edit.setToolTip(str(p) if p else "")
        self.out_edit.setCursorPosition(0)

    def _pick(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Ek dosyalarının kaydedileceği klasörü seçin",
                                             self.out_edit.text())
        if d:
            self.set_output_dir(Path(d))
            self.outputDirChanged.emit(Path(d))
