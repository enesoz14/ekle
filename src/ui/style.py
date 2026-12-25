"""EKLE teması: açık, sade 'dashboard' görünümü (beyaz kenar menü, pastel özet kartları,
yuvarlatılmış kartlar). Kırmızı RGB(200,0,0) yalnızca damga ile ilgili ipuçları içindir."""

from __future__ import annotations

import re
from pathlib import Path

from src import plat

RESOURCES = Path(__file__).resolve().parent / "resources"
ICON_PNG = RESOURCES / "ekle_icon.png"
ICON_ICO = RESOURCES / "ekle.ico"
# SIRA3I I4 (KUSUR-32): işaretli onay kutusunun içindeki beyaz ✓ (QSS `image: url(...)`).
ONAY_ISARETI = RESOURCES / "onay_isareti.svg"
ASAGI_OK = RESOURCES / "asagi_ok.svg"      # açılır kutunun oku

# Temel renkler — platin tema: soğuk gümüş zemin, beyaz yüzey, açık platin kartlar, grafit vurgu.
ACCENT = "#2B3038"
ACCENT_DARK = "#1D2127"
ACCENT_SOFT = "#DDE1E7"
STAMP_RED = "#C80000"
BG = "#DFE2E7"          # pencere zemini ve kenar menü
SURFACE = "#FFFFFF"     # sağdaki yüzen çalışma yüzeyi
CARD = "#ECEEF2"        # yüzey içindeki kartlar
PANEL = "#FFFFFF"
HOVER = "#E6E9ED"
BORDER = "#D5D9DF"
BORDER_STRONG = "#C3C8D0"
TEXT = "#15181C"
MUTED = "#5A626C"     # küçük yazı: zemin/kart/beyaz/seçili satırda ≥ 4,5 kontrast
LAVENDER = CARD
SKY = CARD
# SIRA3I I4 (KUSUR-32): onay kutusu göstergesi — açık/koyu zeminde de ayırt edilsin diye
# kenarlık orta koyulukta; işaretsizken beyaz zemin, işaretliyken vurgu rengi + beyaz ✓.
CHECK_BG = "#FFFFFF"
CHECK_BORDER = "#8D949E"

# Durum renkleri (rozet zemin / yazı)
GREEN = "#276C44"
AMBER = "#8A5A0B"
BADGE_RED = "#B93A32"
BADGES = {
    "green": ("#E4F3E9", "#1E6B3E"),
    "amber": ("#FAF0DD", "#8A5A0B"),
    "red": ("#FAE5E3", "#A8281E"),
    "gray": ("#EFEFEC", "#62625E"),
    "blue": ("#E8ECF4", "#344E80"),
}

# Bilgi şeridi (ana pencere): sarı/uyarı tonu; rozetteki "amber" ailesiyle aynı, yazı zeminde ≥ 7:1 kontrast.
BILGI_ZEMIN = BADGES["amber"][0]
BILGI_KENAR = "#E6D2A4"
BILGI_YAZI = "#4F3406"
BILGI_BASLIK = BADGES["amber"][1]

# Özet kartlarının zeminleri
KPI_COLORS = [CARD, CARD, CARD, CARD]


CONF_SURE = 90     # "Kesin": tek güçlü aday, kanıtlar tutarlı
CONF_LIKELY = 75   # "Muhtemel": göz atılması yeterli; altı "Kontrol edin"


def badge_kind(confidence: float) -> str:
    if confidence >= CONF_SURE:
        return "green"
    if confidence >= CONF_LIKELY:
        return "amber"
    return "red"


def badge_label(confidence: float) -> str:
    """Yüzde yerine anlaşılır seviye: kullanıcı yalnız sarı/kırmızıya bakar."""
    return {"green": "Kesin", "amber": "Muhtemel", "red": "Kontrol edin"}[badge_kind(confidence)]


def badge_color(confidence: float) -> str:
    return BADGES[badge_kind(confidence)][1]


def verbal_badge(confidence: float, status) -> tuple[str, str]:
    """Güven sütununda gösterilen (etiket, renk türü). Yüzde gösterilmez.
    Kullanıcı onayladıysa 'Onaylandı', elle eklendi/değiştirildiyse 'Elle seçildi', reddedildiyse 'Reddedildi';
    aksi hâlde otomatik düzey: Kesin / Muhtemel / Kontrol edin."""
    from src.models.schemas import MatchStatus

    if status == MatchStatus.USER_REJECTED:
        return "Reddedildi", "gray"
    if status == MatchStatus.USER_CONFIRMED:
        return "Onaylandı", "green"
    if status == MatchStatus.MANUAL:
        return "Elle seçildi", "blue"
    return badge_label(confidence), badge_kind(confidence)


CONFIDENCE_HELP = ("Kesin: tek güçlü aday, kanıtlar tutarlı · Muhtemel: göz atın · Kontrol edin: yakın bir "
                   "alternatif var ya da kanıt zayıf; yanlışsa 'Yerine Belge Seç' ile değiştirin")


def annex_ablative(n: int) -> str:
    """'EK-4'ten', 'EK-6'dan', 'EK-1'den' için ek ('ten', 'tan', 'den', 'dan')."""
    last = {1: "den", 2: "den", 3: "ten", 4: "ten", 5: "ten", 6: "dan", 7: "den", 8: "den", 9: "dan"}
    tens = {10: "dan", 20: "den", 30: "dan", 40: "tan", 50: "den", 60: "tan", 70: "ten", 80: "den", 90: "dan"}
    if n % 10:
        return last[n % 10]
    return tens.get(n % 100, "den")


def annex_locative(n: int) -> str:
    """'EK-4'te' / 'EK-6'da' için ek ve 'EK-4'teki' için 'te': 'te', 'ta', 'de', 'da'."""
    last = {1: "de", 2: "de", 3: "te", 4: "te", 5: "te", 6: "da", 7: "de", 8: "de", 9: "da"}
    tens = {10: "da", 20: "de", 30: "da", 40: "ta", 50: "de", 60: "ta", 70: "te", 80: "de", 90: "da"}
    return last[n % 10] if n % 10 else tens.get(n % 100, "de")


def annex_dative(n: int) -> str:
    """'EK-3'e', 'EK-6'ya', 'EK-9'a' için ek ('e', 'ye', 'a', 'ya') — sayının okunuşuna göre."""
    last = {1: "e", 2: "ye", 3: "e", 4: "e", 5: "e", 6: "ya", 7: "ye", 8: "e", 9: "a"}
    tens = {10: "a", 20: "ye", 30: "a", 40: "a", 50: "ye", 60: "a", 70: "e", 80: "e", 90: "a"}
    if n % 10:
        return last[n % 10]
    return tens.get(n % 100, "e")   # yüz, bin ... -> 'e'


def mac_olcek(qss: str) -> str:
    """Mac'te Qt ekranı 72 dpi sayar: `pt` değerleri Windows'takinin 3/4'ü kadar görünür. Yalnız Mac'te 4/3 ile
    büyütülür; öteki platformlarda metin AYNEN döner."""
    if not plat.mac_mu():
        return qss
    return re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)pt\b", lambda m: f"{round(float(m[1]) * 4 / 3, 1):g}pt", qss)


QSS = f"""
* {{ font-family: "Segoe UI Variable Text", "Segoe UI", Arial, sans-serif; font-size: 9pt; color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QDialog#progress {{ background: transparent; }}
QWidget#main {{ background: {BG}; }}
QWidget#panel {{ background: transparent; }}
QFrame#surface {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 22px; }}

/* Kenar menü: zeminle aynı renk, kartlar beyaz */
QFrame#sidebar {{ background: transparent; border: none; }}
QLabel#brand {{ font-family: Bahnschrift, "Segoe UI Light", "Segoe UI"; font-size: 21pt; font-weight: 300;
    color: {TEXT}; background: transparent; letter-spacing: 6px; }}
QLabel#brandSub {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#navCaption {{ color: {MUTED}; font-size: 8pt; font-weight: 600; letter-spacing: 0.6px; }}
QLabel#footnote {{ color: {MUTED}; font-size: 8pt; }}

/* Üst çubuk */
QLabel#crumbMuted {{ color: {MUTED}; font-size: 10pt; }}
QLabel#crumb {{ font-size: 10pt; font-weight: 600; }}

/* Başlıklar */
QLabel#title {{ font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 16pt; font-weight: 600; color: {TEXT}; }}
QLabel#subtitle {{ color: {MUTED}; }}
QLabel#sectionTitle {{ font-family: "Segoe UI Variable Display", "Segoe UI"; font-weight: 600; font-size: 10.5pt; }}
QLabel#muted {{ color: {MUTED}; }}

/* Kartlar: beyaz yüzey üzerinde yumuşak gri, kenarlıksız */
QFrame#card {{ background: {CARD}; border: 1px solid {CARD}; border-radius: 20px; }}
/* KUSUR-31 (SIRA3I I6): çekmece BOŞKEN de bırakma hedefidir; sürükleme üzerine gelince vurgu. */
QFrame#card[birakma="true"] {{ border: 1px dashed {TEXT}; background: {ACCENT_SOFT}; }}
QFrame#kpi {{ border: none; border-radius: 20px; }}
QLabel#kpiTitle {{ font-weight: 500; font-size: 9pt; color: #454B54; background: transparent; }}
QLabel#kpiValue[yogun="true"] {{ font-size: 17pt; }}
QLabel#kpiValue {{ font-family: "Segoe UI Variable Display", "Segoe UI"; font-weight: 600; font-size: 22pt;
    background: transparent; }}
QLabel#kpiSub {{ color: {MUTED}; font-size: 8pt; background: transparent; }}
QFrame#chip {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 18px; }}

/* Dosya seçim alanları */
QFrame#dropzone {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 18px; }}
QFrame#dropzone[hover="true"] {{ border: 1px dashed {TEXT}; background: {ACCENT_SOFT}; }}
QFrame#dropzone[filled="true"] {{ border: 1px solid {BORDER}; background: {PANEL}; }}

/* Düğmeler */
QPushButton {{ background: {PANEL}; border: 1px solid {BORDER_STRONG}; border-radius: 12px; padding: 7px 14px; }}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:disabled {{ color: #A9AFB8; background: #EEF0F3; border-color: {BORDER}; }}
QPushButton#primary {{ background: {ACCENT}; color: white; border: none; font-weight: 600; padding: 10px 18px;
    border-radius: 14px; }}
QPushButton#primary:hover {{ background: #3E444E; }}
QPushButton#primary:disabled {{ background: #C9CDD4; color: #F4F5F7; }}
QPushButton#dark {{ background: {ACCENT}; color: white; border: none; font-weight: 600; padding: 9px 18px;
    border-radius: 14px; }}
QPushButton#dark:hover {{ background: #3E444E; }}
QPushButton#dark:disabled {{ background: #C9CDD4; color: #F4F5F7; }}
QPushButton#soft {{ background: {ACCENT_SOFT}; color: {TEXT}; border: none; font-weight: 600; padding: 6px 13px; }}
QPushButton#soft:hover {{ background: #D2D7DE; }}
QPushButton#soft:disabled {{ background: #EEF0F3; color: #A9AFB8; }}
QPushButton#ghost {{ background: transparent; border: none; color: {MUTED}; padding: 6px 10px; }}
QPushButton#ghost:hover {{ color: {TEXT}; background: {HOVER}; }}
QPushButton#link {{ border: none; background: transparent; color: {TEXT}; text-align: left; font-weight: 600;
    font-size: 10pt; padding: 4px 2px; }}
QPushButton#link:hover {{ color: #4D545E; }}
QPushButton#seg, QPushButton#segStamp {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 11px;
    padding: 6px 14px; }}
QPushButton#seg:checked {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}
QPushButton#segStamp:checked {{ background: {STAMP_RED}; color: white; border-color: {STAMP_RED}; }}

QToolButton {{ border: 1px solid {BORDER}; border-radius: 10px; background: {PANEL}; padding: 4px 9px; }}
QToolButton:hover {{ background: {HOVER}; }}
QToolButton:disabled {{ color: #A9AFB8; }}
QToolButton#ok {{ color: {GREEN}; font-weight: 700; border-radius: 9px; padding: 0px; }}
QToolButton#no {{ color: {BADGE_RED}; font-weight: 700; border-radius: 9px; padding: 0px; }}
QToolButton#replace {{ color: {MUTED}; padding: 0px 9px; }}
QToolButton#replace:hover {{ color: {TEXT}; }}
QToolButton#replaceStrong {{ background: {PANEL}; color: {TEXT}; border: 1px solid {TEXT};
    font-weight: 600; padding: 0px 10px; }}
QToolButton#replaceStrong:hover {{ background: {TEXT}; color: white; }}

/* Bilgi (i) simgesi */
QLabel#info {{ color: {MUTED}; border: 1px solid {BORDER_STRONG}; border-radius: 8px; font-size: 7.5pt;
    font-weight: 700; font-family: Georgia, "Times New Roman", serif; font-style: italic; background: {PANEL}; }}
QLabel#info:hover {{ color: white; background: {TEXT}; border-color: {TEXT}; }}

/* Seçenek kartları */
QFrame#option {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 14px; }}
QFrame#option[selected="true"] {{ background: {PANEL}; border: 1px solid {TEXT}; }}

QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; }}
/* Windows 11 stili + QSS birlikteyken seçili yuvarlak hiç, işaretli kutu ise bozuk çiziliyordu
   (Qt 6.11); tablo kutularındaki gibi göstergeler açıkça çizilir. */
QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px; height: 14px; border: 1px solid {CHECK_BORDER}; background: {CHECK_BG};
}}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {TEXT}; }}
QCheckBox::indicator:checked {{
    background: {ACCENT}; border-color: {ACCENT_DARK}; image: url("{ONAY_ISARETI.as_posix()}");
}}
QRadioButton::indicator:checked {{
    border-color: {ACCENT_DARK};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 {ACCENT}, stop:0.55 {ACCENT}, stop:0.65 {CHECK_BG}, stop:1 {CHECK_BG});
}}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
    background: #EEF0F3; border-color: #C3C8D0;
}}
/* D3: sol paneldeki yapay zekâ çipi (246 px sabit genişlik) — “Yapay zekâ desteğini kullan” %100–%150'de son
   harfi kırpılıyordu; yalnız bu çipte gösterge–metin boşluğu daraltılır (gerekli kazanç ≈6 px). */
QFrame#chip QCheckBox {{ spacing: 2px; }}
/* SIRA3I I4 (KUSUR-32): ağaç/çekmece satırlarındaki onay kutusu göstergesi. QSS verilmediğinde
   işaretsiz kutu zeminden ayırt edilemiyordu (boş kutu "kayboluyordu"). Gösterge açıkça çizilir:
   işaretsizken beyaz zemin + koyu kenarlık, işaretliyken vurgu rengi + beyaz ✓ (SVG). */
QTreeView::indicator, QTreeWidget::indicator {{
    width: 14px; height: 14px; border: 1px solid {CHECK_BORDER}; border-radius: 4px;
    background: {CHECK_BG};
}}
QTreeView::indicator:hover, QTreeWidget::indicator:hover {{ border-color: {TEXT}; }}
QTreeView::indicator:checked, QTreeWidget::indicator:checked {{
    background: {ACCENT}; border-color: {ACCENT_DARK}; image: url("{ONAY_ISARETI.as_posix()}");
}}
QTreeView::indicator:disabled, QTreeWidget::indicator:disabled {{
    background: #EEF0F3; border-color: #C3C8D0;
}}
QLineEdit, QPlainTextEdit, QListWidget, QTreeWidget, QTableWidget, QTextEdit, QComboBox {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
}}
QLineEdit {{ padding: 6px 10px; color: #454B54; }}
QComboBox {{ padding: 5px 10px; }}
/* Windows 11 biçemi açılır düğmeyi kendi köşeli çerçevesiyle çiziyordu; kutunun yuvarlak kenarı bozuluyordu. */
QComboBox::drop-down {{ border: none; background: transparent; width: 26px; }}
QComboBox::down-arrow {{ image: url("{ASAGI_OK.as_posix()}"); width: 12px; height: 12px; }}
QPlainTextEdit {{ font-family: Consolas, "Cascadia Mono", monospace; font-size: 8.5pt; color: #363B43; }}
/* Ağaç ve tablolar kartın içinde beyaz bir iç kart gibi durur */
QTreeWidget, QTableWidget {{ border: 1px solid {BORDER}; border-radius: 14px; padding: 2px 4px; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER};
    padding: 8px 6px; font-weight: 500; color: {MUTED}; }}
QTreeWidget::item {{ padding: 5px 2px; border: none; }}
QTreeWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
QTreeWidget::item:hover {{ background: #F1F3F6; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 14px; }}
QSplitter::handle:vertical {{ height: 14px; }}
QScrollArea#previewArea {{ border: none; border-radius: 14px; background: #E4E7EC; }}
QScrollArea#ayarlarKaydirma, QScrollArea#ayarlarKaydirma > QWidget > QWidget#ayarlarIcerik,
QScrollArea#sidebarKaydirma, QScrollArea#sidebarKaydirma > QWidget > QWidget#sidebarGovde,
QScrollArea#calismaKaydirma {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #C6CBD3; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #AEB4BE; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #C6CBD3; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QProgressBar {{ border: none; border-radius: 3px; background: #E4E7EC; text-align: center; max-height: 6px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 8px; border-radius: 10px; }}
QStatusBar {{ background: {BG}; color: {MUTED}; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; padding: 6px; }}
QMenu::item {{ padding: 6px 14px; border-radius: 8px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}

/* İlerleme penceresi */
QLabel#progTitle {{ font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 14pt; font-weight: 600; }}
QLabel#stepLabel {{ font-size: 10pt; }}
QLabel#stepLabel[state="pending"] {{ color: {MUTED}; }}
QLabel#stepLabel[state="active"] {{ font-weight: 600; color: {TEXT}; }}
QLabel#stepLabel[state="done"] {{ color: {TEXT}; }}
QLabel#stepLabel[state="failed"] {{ color: {BADGE_RED}; }}
QLabel#stepPct {{ font-size: 10pt; color: {MUTED}; font-weight: 600; }}
QLabel#stepPct[state="active"] {{ color: {TEXT}; }}
QLabel#stepPct[state="done"] {{ color: {GREEN}; }}
QFrame#stepRow {{ background: transparent; border-radius: 12px; }}
QFrame#stepRow[state="active"] {{ background: {CARD}; }}

/* Bilgi şeridi: soru sormayan, işi durdurmayan sarı not alanı (ana pencere, özet kartlarının altı) */
QFrame#bilgiSeridi {{ background: {BILGI_ZEMIN}; border: 1px solid {BILGI_KENAR}; border-radius: 12px; }}
QFrame#bilgiSeridi QLabel {{ background: transparent; color: {BILGI_YAZI}; }}
QLabel#bilgiSeridiBaslik {{ color: {BILGI_BASLIK}; font-weight: 600; }}
QLabel#delilAyriUyari {{ background: {BILGI_ZEMIN}; color: {BILGI_YAZI}; border: 1px solid {BILGI_KENAR}; border-radius: 8px; padding: 8px; }}
QScrollArea#bilgiSeridiGovde {{ background: transparent; border: none; }}
QScrollArea#bilgiSeridiGovde > QWidget > QWidget {{ background: transparent; }}
QPushButton#bilgiSeridiKapat {{ background: transparent; border: none; border-radius: 11px; color: {BILGI_BASLIK};
    font-size: 13pt; padding: 0; min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px; }}
QPushButton#bilgiSeridiKapat:hover {{ background: rgba(138, 90, 11, 0.16); }}
QPushButton#bilgiSeridiAc {{ background: transparent; border: none; border-radius: 11px; color: {BILGI_BASLIK};
    font-weight: 600; padding: 0 8px; min-height: 22px; max-height: 22px; }}
QPushButton#bilgiSeridiAc:hover {{ background: rgba(138, 90, 11, 0.16); }}
"""

QSS = mac_olcek(QSS)
