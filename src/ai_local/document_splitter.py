"""Birleşik PDF'i mantıksal alt belgelere ayırma (Karar 1) + ortak belge türü / tarih / tutar yardımcıları.

Sayfa sınırı kararı üç sinyal grubunun birleşimidir:
    (a) sezgisel: başlık/belge türü anahtar sözcüğü, "(devam)" / "Sayfa 2/3" sürekliliği, dil değişimi,
        tekrar eden üst bilgi;
    (b) gömme (bge-m3) benzerliği: önceki sayfanın sonu ile sonraki sayfanın başı + tüm sayfa benzerliği;
    (c) yalnızca belirsiz sınırlarda LLM hakemliği (kısa istem).
Ollama yoksa yalnız (a) ile çalışır.

Bozuk kodlama toleransı: Latin-1 yazı tipiyle üretilmiş PDF'lerde Ş/İ/ı/ğ harfleri '·' (U+00B7) çıkar;
anahtar sözcük eşleştirme bu karakteri i/s/g için joker sayar.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

from src.ai_local import ollama_client
from src.gunluk_maske import gizli_hata
from src.models.schemas import ClientDocument, DocumentSegment, FileType
from src.parsers.client_folder_indexer import detect_language
from src.parsers.petition_analyzer import normalize_text, tr_lower

log = logging.getLogger(__name__)

SPLIT_THRESHOLD = 50.0
AMBIGUOUS_BAND = (15.0, 65.0)
# K27: LLM hakemi YENİ BİR BÖLME yaratabilsin diye kuralların en az bu puanı vermiş olması gerekir. Küçük model
# 'yeni belge' demeye çok yatkındır: gerçek ortamlarda hakeme sorulan 15-32 puanlık sınırların hiçbiri (büyük harfli
# ara başlık, tekrar eden belge türü başlığı, dil değişimi) gerçek sınır değildi, ama model hepsine %85-95 güvenle
# 'yeni' dedi ve fatura/dilekçe/sözleşme parçalanıp ekler yanlış bölündü. Bu puanın altında kural kararı (bölme yok)
# geçerlidir ve hakem hiç çağrılmaz; üstünde hakem hem bölebilir hem bölmeyi geri alabilir.
LLM_SPLIT_MIN_SCORE = 40.0
# Sayfa ayırma hakemliği büyük modelle ~10 sn/çağrı: 460 sayfalık bir klasörde 90+ çağrı (15+ dk) oluyordu.
# Belge başına ve çalışma başına üst sınır; sınır dolunca kural tabanlı karar geçerli.
LLM_SPLIT_PER_DOC = 4
LLM_SPLIT_PER_RUN = 24

# --------------------------------------------------------------------------- #
# Metin katlama ve anahtar sözcük eşleştirme
# --------------------------------------------------------------------------- #

_JOKER = "·�"


def fold_text(s: str) -> str:
    """Küçük harf + ASCII katlama (Türkçe duyarlı). '·' korunur. ı->i, ş->s, ğ->g ..."""
    s = tr_lower(normalize_text(s or ""))
    s = unicodedata.normalize("NFKD", s)
    if not s.isascii():   # ASCII'de birleşik işaret olamaz; değilse yalnız TEKİL ASCII dışı karakterler sınanır
        sil = {ord(ch): None for ch in set(s) if ord(ch) > 127 and unicodedata.combining(ch)}
        if sil:
            s = s.translate(sil)
    return s.replace("ı", "i").replace("﴾", "(").replace("﴿", ")")


def kw_regex(kw: str) -> re.Pattern:
    """Katlanmış anahtar sözcük -> regex; i/s/g harfleri '·' ile de eşleşir; sözcük başı zorunlu."""
    parts = []
    for ch in kw:
        if ch in "isg":
            parts.append(f"[{ch}{_JOKER}]")
        elif ch == " ":
            parts.append(r"\s+")
        else:
            parts.append(re.escape(ch))
    return re.compile(r"(?<![a-z])" + "".join(parts))


# kanonik tür -> katlanmış anahtar sözcükler (TR + EN)
DOC_TYPES: dict[str, tuple[str, ...]] = {
    "Sözleşme": ("sozlesme", "contract", "agreement", "kontrat", "protokol", "purchase order"),
    "İhtarname": ("ihtarname", "ihtar", "legal notice"),
    "Dekont": ("dekont", "havale", "swift", "hesap hareketi", "bank statement", "wire transfer", "ekstre",
               "payment advice", "remittance advice", "transfer confirmation", "mt103"),
    "Fesih Bildirimi": ("fesih", "termination letter", "notice of termination", "termination notice"),
    "Yetki Belgesi": ("yetkilendirme", "letter of appointment", "appointment letter", "letter of authority",
                      "authorization letter"),
    "Fatura": ("fatura", "invoice"),
    "Makbuz": ("makbuz", "receipt"),
    "Vekaletname": ("vekaletname", "vekalet", "power of attorney"),
    # "TENSİP TUTANAĞI" (ğ) ve "Tensip Zaptı" (yoksa türsüz kalıp müzekkere sanılıyor)
    "Tutanak": ("tutanak", "tutanag", "tensip", "minutes"),
    "Konşimento": ("konsimento", "bill of lading"),
    "Mütalaa": ("mutalaa", "mutalaasi", "hukuki gorus", "legal opinion"),
    "Karar": ("yargitay", "hukuk genel kurulu", "hukuk dairesi", "bolge adliye mahkemesi", "gerekceli karar",
              # Değişik iş (ihtiyati haciz) kararı türsüz kalıp "Dilekçe" sayılıyordu
              "degisik is karar", "ihtiyati haciz karar"),
    "Müzekkere": ("muzekkere",),
    "Dilekçe": ("dilekce", "petition"),
    "Rapor": ("rapor", "report"),
    "Senet": ("senet", "promissory"),
    "Tapu": ("tapu", "title deed"),
    "İrsaliye": ("irsaliye", "delivery note", "waybill"),
    "Şartname": ("sartname", "specification"),
    "Teklif": ("teklif", "quotation", "proforma"),
    "Sertifika": ("sertifika", "certificate"),
    # Fatura sayfalarının ardından gelen "… SİGORTA POLİÇESİ" başlıklı sayfalar türsüz kalıp faturaya katılıyordu
    "Poliçe": ("police", "insurance policy", "zeyilname"),
    # Kesinleşme şerhi ve tebliğ mazbatası kararla aynı esas no'yu taşır; türleri tanınmazsa karar ekine gidiyordu
    "Kesinleşme Şerhi": ("kesinlesme serhi", "kesinlesmistir", "kesinlesme sahadetnamesi"),
    "Tebliğ Mazbatası": ("teblig mazbatasi", "tebligat mazbatasi", "bu zarfta"),
    # e-posta: belge başlığında değil, üst bilgi satırlarında ("Kimden: …", "Gönderme Tarihi: …") ya da ek başlığında
    # ("ret mailleri", "e-postalar") aranır; "e-posta" tek başına anahtar değil (her faturanın antetinde geçer)
    "E-posta": ("kimden", "gonderme tarihi", "mailleri", "maillerini", "e-postalar", "eposta yazisma",
                "e-posta yazisma", "e-posta kayit", "e-mail yazisma"),
}
_TYPE_RX: dict[str, list[re.Pattern]] = {t: [kw_regex(k) for k in kws] for t, kws in DOC_TYPES.items()}
# Mahkemeye hitap ("… Hukuk Dairesine", "… Mahkemesine") kararın değil dilekçenin işaretidir.
_TYPE_RX["Karar"] = [re.compile(rx.pattern + r"(?!n[ea]\b)") for rx in _TYPE_RX["Karar"]]
# E-posta/takvim arayüzünün "Yeni Zaman Teklif Et" düğmesi bir fiyat teklifi belgesi değildir (K25): "teklif et" fiili,
# belge türü kanıtı sayılmaz.
_TYPE_RX["Teklif"] = [re.compile(rx.pattern + r"(?!\s*et(?:v|\b))") if rx.pattern.endswith("f") else rx
                      for rx in _TYPE_RX["Teklif"]]
# "İstinafa Cevap Dilekçesidir." / "CEVAP DİLEKÇESİ": dilekçenin kendi başlık satırı
_PETITION_TITLE_RX = re.compile(r"dilekce(si|sidir|mizdir)?\W*$")
# Birbirine yakın türler (eşleştirmede kısmi puan)
RELATED_TYPES = {frozenset({"Dekont", "Makbuz"}), frozenset({"Fatura", "Makbuz"})}  # serbest meslek makbuzu ~ fatura


def types_in(text: str, limit: Optional[int] = None) -> list[tuple[int, str]]:
    """Metinde geçen kanonik türler: [(ilk konum, tür)] konuma göre sıralı."""
    f = fold_text(text)[:limit] if limit else fold_text(text)
    found: dict[str, int] = {}
    for t, rxs in _TYPE_RX.items():
        for rx in rxs:
            m = rx.search(f)
            if m and (t not in found or m.start() < found[t]):
                found[t] = m.start()
    return sorted((pos, t) for t, pos in found.items())


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in normalize_text(text).splitlines() if ln.strip()]


# Dilekçe biçimi: mercie hitap satırı ("… İCRA MÜDÜRLÜĞÜNE", "… MAHKEMESİ'NE") + vekil/avukat imzası. Mahkeme
# kararı ve ihtarname vekil satırı taşır ama hitap taşımaz; müzekkere hitap taşır ama makam imzalıdır.
_HITAP_RX = re.compile(r"(?:mudurlugu|mahkemesi|baskanligi|savciligi|hakimligi|dairesi|bassavciligi|noterligi"
                       r"|komisyonu|kurulu|bakanligi|valiligi|kaymakamligi|genel kurulu)\W?n[ea]\W*$")
_VEKIL_RX = re.compile(r"vekil")
_AVUKAT_RX = re.compile(r"(?<![a-z])av\.?\s+[a-z]|avukat")
# Makamın giden yazısı (müzekkere, ihbarname, karar): imza ya da kapanış makamındır
_MAKAM_RX = re.compile(r"rica olunur|rica ederim|icra muduru(?![a-z])|mudur yardimcisi|zabit katibi"
                       r"|(?<![a-z])hakim(?![a-z])|(?<![a-z])katip(?![a-z])")


def dilekce_bicimli(text: str) -> bool:
    """Metin bir dilekçe biçiminde mi: ilk satırlarda mercie hitap VE vekil/avukat imzası (ikisi birlikte).
    Makamın kendi yazısı (müzekkere, karar) sayılmaz."""
    if not text or not text.strip():
        return False
    lines = _lines(text)
    if not any(len(ln) <= 90 and _HITAP_RX.search(fold_text(ln)) for ln in lines[:15]):
        return False
    f = fold_text(normalize_text(text))
    # İmza dilekçenin SONUNDADIR: bilirkişi raporu ve mahkeme kararı da mahkemeye hitaplı olup taraf künyesinde
    # "DAVACI VEKİLİ : Av. …" taşır (yoksa rapor dilekçe sanılıp açıkta kalıyor); onların sonu
    # bilirkişi/hâkim imzasıdır.
    son = f.rstrip()[-SIGNATURE_TAIL:]
    if not (_VEKIL_RX.search(son) and _AVUKAT_RX.search(son)):
        return False
    return not _MAKAM_RX.search(f)


SIGNATURE_TAIL = 400   # dilekçe imzasının arandığı son karakterler


# İcra dairesinin kurumlara giden yazısı (tapu/banka/trafik müzekkeresi, haciz ihbarnamesi): üst bilgide icra
# dairesi, metinde giden yazı ifadesi. Tapu müdürlüğüne yazılan müzekkere "Tapu" sayılmasın.
_ICRA_HDR_RX = re.compile(r"icra (?:dairesi|mudurlugu)")
_GIDEN_YAZI_RX = re.compile(r"rica olunur|haciz ihbarnamesi|muzekkere|serhin(?:in)? (?:eklen|islen)|mahrumiyet"
                            r"|bildirilmesi rica|gonderilmesi rica")


def _icra_yazisi(lines: list[str], text: str) -> bool:
    if not any(_ICRA_HDR_RX.search(fold_text(ln)) for ln in lines[:8]):
        return False
    return bool(_GIDEN_YAZI_RX.search(fold_text(text)[:4000]))


# Büyük harfli tür sözcüğü kanıtı için dışlanan genel türler: gövdede/künyede büyük harfle sık geçer ("RAPOR NO",
# "TAPU VE KADASTRO", "HAVALE", "KİMDEN", "TEKLİF").
_CAPS_WORD_SKIP = {"Rapor", "Tapu", "Dekont", "Teklif", "E-posta", "Fesih Bildirimi", "Şartname"}
_CAPS_WORD_RX = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü]+")


def _caps_word_type(lines: list[str]) -> Optional[tuple[str, str]]:
    """İlk satırlarda tamamen BÜYÜK harfli, ≥5 harfli bir sözcük bir türün anahtar sözcüğüyle (tam sözcük ya da
    kök+kısa ek) eşleşiyorsa (VEKALETNAME, İHTARNAMESİ) (tür, satır). OCR'lı noter belgesinde başlık, antet
    çöpünün ardından başka metinle aynı satırda gelir; gövdedeki küçük harfli geçişlerden güçlü kanıttır."""
    for ln in lines:
        for w in _CAPS_WORD_RX.findall(ln):
            if len(w) < 5 or not w.isupper():
                continue
            fw = fold_text(w)
            for t, rxs in _TYPE_RX.items():
                if t in _CAPS_WORD_SKIP:
                    continue
                for rx in rxs:
                    m = rx.match(fw)
                    if m and len(fw) - m.end() <= 5 and " " not in rx.pattern and "\\s" not in rx.pattern:
                        return t, ln
    return None


def detect_doc_type(text: str) -> tuple[str, str]:
    """(kanonik tür, başlık satırı). Önce ilk 8 satırdaki kısa (başlık benzeri) satırlara bakılır; sonra
    ilk 1500 karakterde en sık geçen tür. Bulunamazsa ('', ilk satır)."""
    lines = _lines(text)
    if dilekce_bicimli(text):
        hitap = next((ln for ln in lines[:15] if len(ln) <= 90 and _HITAP_RX.search(fold_text(ln))), "")
        return "Dilekçe", hitap or (lines[0] if lines else "")
    for ln in lines[:8]:
        if len(ln) > 90:
            continue
        found = types_in(ln)
        if found:
            if found[0][1] == "Tapu" and _icra_yazisi(lines, text):
                return "Müzekkere", ln   # tapu müdürlüğüne yazılmış icra müzekkeresi
            return found[0][1], ln
    # Mahkeme kararlarında başlık satırı uzun künyenin ardından gelir ("T.C. / … Adalet Komisyonu / … MAHKEMESİ /
    # DEĞİŞİK İŞ KARAR"): yalnız başlık düzenindeki kısa satır kabul edilir.
    for ln in lines[8:15]:
        if len(ln) <= 40 and _is_title_line(ln):
            t = _title_type(ln)
            if t:
                return t, ln
    if _icra_yazisi(lines, text):
        return "Müzekkere", (lines[0] if lines else "")
    # Antetli dilekçelerde başlık satırı ilk 8 satırdan sonra gelir (antet + muhatap mahkeme)
    for ln in lines[8:40]:
        if len(ln) <= 60 and _PETITION_TITLE_RX.search(fold_text(ln)):
            return "Dilekçe", ln
    t = _caps_word_type(lines[:15])
    if t:
        return t[0], t[1]
    head = fold_text(text)[:1500]
    best, best_n = "", 0
    for t, rxs in _TYPE_RX.items():
        n = sum(len(rx.findall(head)) for rx in rxs)
        if n > best_n:
            best, best_n = t, n
    return best, (lines[0] if lines else "")


# --------------------------------------------------------------------------- #
# Tarih ve tutar çıkarımı (TR + EN biçimleri)
# --------------------------------------------------------------------------- #

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10,
    "nov": 11, "dec": 12,
    "ocak": 1, "subat": 2, "mart": 3, "nisan": 4, "mayis": 5, "haziran": 6, "temmuz": 7, "agustos": 8,
    "eylul": 9, "ekim": 10, "kasim": 11, "aralik": 12,
}
_MON_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_D_NUM = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?!\d)")
_D_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_D_MDY = re.compile(rf"\b({_MON_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b")
# "23rd of October 2019", '23" of October 2019' (OCR tırnak gürültüsü), "5 Mar. 2021"
_D_DMY = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\"'”’]*\s+(?:of\s+)?({_MON_ALT})\.?,?\s+(\d{{4}})\b")


def extract_dates(text: str) -> list[date]:
    f = fold_text(text)
    out: list[date] = []

    def add(y: int, m: int, d: int) -> None:
        try:
            v = date(y, m, d)
        except ValueError:
            return
        if v not in out:
            out.append(v)

    for m in _D_NUM.finditer(f):
        add(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    for m in _D_ISO.finditer(f):
        add(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    for m in _D_MDY.finditer(f):
        add(int(m.group(3)), _MONTHS[m.group(1)], int(m.group(2)))
    for m in _D_DMY.finditer(f):
        add(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1)))
    return sorted(out)


_CUR_MAP = {"tl": "TL", "try": "TL", "₺": "TL", "usd": "USD", "$": "USD", "dolar": "USD", "eur": "EUR",
            "€": "EUR", "euro": "EUR", "gbp": "GBP", "£": "GBP"}
_CUR = r"(?:TL|TRY|USD|EUR|GBP|₺|\$|€|£|Euro|Dolar)"
_NUM = r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_AMT_POST = re.compile(rf"(?<![\d.,])({_NUM})\s*({_CUR})(?![A-Za-zÇĞİÖŞÜçğıöşü])", re.IGNORECASE)
_AMT_PRE = re.compile(rf"(?<![A-Za-z])({_CUR})\s*({_NUM})(?![\d])", re.IGNORECASE)


def _number_value(num: str) -> Optional[Decimal]:
    """'9,000.00' / '85.000,00' / '15.000' / '9,5' -> Decimal."""
    has_d, has_c = "." in num, "," in num
    try:
        if has_d and has_c:
            dec_sep = "." if num.rfind(".") > num.rfind(",") else ","
            thou = "," if dec_sep == "." else "."
            return Decimal(num.replace(thou, "").replace(dec_sep, "."))
        if has_d or has_c:
            sep = "." if has_d else ","
            if num.count(sep) > 1:
                return Decimal(num.replace(sep, ""))
            tail = num.split(sep)[1]
            if len(tail) == 3:
                return Decimal(num.replace(sep, ""))
            return Decimal(num.replace(sep, "."))
        return Decimal(num)
    except InvalidOperation:
        return None


def format_amount(value: Decimal, cur: str) -> str:
    """Analizör biçimi: '15.000 USD', '85.000,50 TL'."""
    whole = int(value)
    frac = value - whole
    s = f"{whole:,}".replace(",", ".")
    if frac:
        s += "," + f"{frac:.2f}"[2:]
    return f"{s} {cur}"


def parse_amount_value(s: str) -> Optional[tuple[Decimal, str]]:
    """'15.000 USD' / 'USD 9,000.00' / '85.000,00 TL' -> (Decimal, 'USD')."""
    for rx, ni, ci in ((_AMT_POST, 1, 2), (_AMT_PRE, 2, 1)):
        m = rx.search(s.strip())
        if m:
            v = _number_value(m.group(ni))
            if v is not None:
                return v, _CUR_MAP[m.group(ci).lower()]
    return None


def extract_amounts(text: str) -> list[str]:
    text = normalize_text(text)
    seen: dict[tuple[Decimal, str], None] = {}
    for rx, ni, ci in ((_AMT_POST, 1, 2), (_AMT_PRE, 2, 1)):
        for m in rx.finditer(text):
            v = _number_value(m.group(ni))
            if v is not None and v > 0:
                seen.setdefault((v, _CUR_MAP[m.group(ci).lower()]), None)
    return [format_amount(v, c) for v, c in seen]


# --------------------------------------------------------------------------- #
# Sayfa özellikleri
# --------------------------------------------------------------------------- #

_CONT_RX = re.compile(r"\bdevam(?:i)?\b|\(?\s*continued\b|\bcont'd\b|\bdevaminda\b")
_PAGENUM_RX = re.compile(r"(?:sayfa|page|syf\.?|s\.)\s*(\d{1,3})\s*(?:/|of|-)\s*(\d{1,3})")
_BARE_PAGENUM_RX = re.compile(r"^\W*(\d{1,3})\s*/\s*(\d{1,3})\W*$")


class _Page:
    def __init__(self, text: str) -> None:
        # PDF yazı tipleri tire glifini çoğu kez U+00AD (yumuşak tire) olarak verir ("e\xadFatura");
        # tireye çevrilmezse e-belge başlığı ("e-Fatura", "e-Arşiv") tanınmaz.
        self.text = normalize_text(text or "").replace("\u00ad", "-")
        self.lines = _lines(self.text)
        self.head = self.lines[:3]
        self.dtype, self.title_line = detect_doc_type(self.text)
        fh = [fold_text(x) for x in self.lines[:3]]
        self.continuation = any(_CONT_RX.search(x) for x in fh)
        if not self.continuation:
            # Antetsiz devam sayfasında işaret künye satırlarının arasında olabilir ("Fatura Tarihi: … (devam sayfası)"):
            # yalnız parantez içi açık "(devam …)" ifadesi 4-6. satırlarda da aranır.
            self.continuation = any(re.search(r"\(\s*devam\b[^)]*\)", fold_text(x)) for x in self.lines[3:6])
        self.pagenum: Optional[tuple[int, int]] = None
        for ln in [fold_text(x) for x in (self.lines[:3] + self.lines[-3:])]:
            m = _PAGENUM_RX.search(ln) or _BARE_PAGENUM_RX.match(ln)
            if m:
                self.pagenum = (int(m.group(1)), int(m.group(2)))
                break
        letters = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", self.text)
        self.lang: Optional[str] = detect_language(self.text) if len(letters) >= 60 else None
        first = self.lines[0] if self.lines else ""
        fl = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", first)
        self.caps_title = bool(len(fl) >= 4 and len(first) <= 70 and sum(c.isupper() for c in fl) / len(fl) > 0.8
                               and not _ENUM_HEADING_RX.match(first) and not first.rstrip().endswith((",", ";")))
        self.first_fold = fold_text(first)
        # Başlık gibi görünen ve belge türü içeren satır (gövde metnindeki "sözleşme" vb. geçişler sayılmaz)
        # Sütun düzenli taramada başlık satırı geniş boşlukla ayrılmış hücrelerden oluşur ("MAKİNA KIRILMASI SİGORTA
        # POLİÇESİ          YENİLEME"): her hücre ayrı bir satır gibi sınanır.
        self.title_type = next((t for ln in self.lines[:3] for cell in re.split(r"\s{3,}", ln) if _is_title_line(cell)
                                for t in [_title_type(cell)] if t), "")
        # Sayfa küçük harfle / bağlaçla başlıyorsa önceki sayfadaki cümlenin devamıdır
        self.starts_mid_sentence = bool(first[:1].islower() or re.match(r"(ve|veya|ile|ancak|ise)\b", first))
        self.issuer = _issuer(self.lines[:2])
        self.digit_ratio = sum(ch.isdigit() for ch in self.text) / max(1, len(self.text))
        self.vocab = set(re.findall(r"[a-z]{4,}", fold_text(self.text)))
        ftext = fold_text(self.text[:1500])
        self.email_ish = len(_EMAIL_HDR_RX.findall(fold_text("\n".join(self.lines[:14])))) >= 2 \
            or bool(re.search(r"elektronik posta|this e-?mail|confidential", ftext[:600])) \
            or bool(re.search(r"merhaba|dear |hello", fold_text(" ".join(self.lines[:2])))
                    and re.search(r"saygilarimla|best regards|kind regards|regards,", ftext))
        head3 = fold_text(" ".join(self.lines[:3]))
        m = _EDOC_RX.search(head3)
        self.e_doc = m.group(0).replace(" ", "-") if m else ""
        self.footer_num: Optional[int] = None
        for ln in (self.lines[-2:] + self.lines[:1]):
            m = re.fullmatch(r"\W*(\d{1,3})\W*", ln)
            if m:
                self.footer_num = int(m.group(1))
                break
        self.head_type = ""        # antetten sonraki ilk satırdaki tür (strip_boilerplate doldurur)
        self.boiler_head = False   # sayfa, belgenin tekrar eden antetiyle açılıyor (_mark_boilerplate doldurur)

    def strip_boilerplate(self, keys: set[str]) -> None:
        """Belgenin her sayfasında tekrar eden antet/alt bilgi satırları (OCR farklarıyla: 'i DEGERLEME',
        '& DANIŞMANLIK HİZMETLERİ A.Ş.') başlık sayılmaz: büyük harfli başlık ve başlıktaki tür, antetten sonraki
        ilk gerçek satırlardan yeniden hesaplanır (yoksa uzun rapor her antette bölünüyor)."""
        # İlk 4 satırda tekrar eden bir antet satırı varsa, o satıra kadar olan her şey (OCR'da bazı sayfalarda
        # okunamayan "GAYRİMENKUL" gibi logo satırları dahil) antettir.
        last = max((i for i, ln in enumerate(self.lines[:4]) if _boiler_key(ln) in keys), default=-1)
        if last < 0:
            return
        body = list(self.lines[last + 1:])
        while body and (_boiler_key(body[0]) in keys or len(re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", body[0])) < 3):
            body.pop(0)
        self.boiler_head = True
        first = body[0] if body else ""
        ft = types_in(first) if first and _is_title_line(first) else []
        self.head_type = ft[0][1] if ft else ""
        fl = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", first)
        self.caps_title = bool(len(fl) >= 4 and len(first) <= 70 and sum(c.isupper() for c in fl) / len(fl) > 0.8
                               and not _ENUM_HEADING_RX.match(first) and not first.rstrip().endswith((",", ";"))
                               and _boiler_key(first) not in keys)
        self.title_type = next((t for ln in body[:3] if _boiler_key(ln) not in keys
                                for cell in re.split(r"\s{3,}", ln) if _is_title_line(cell)
                                for t in [_title_type(cell)] if t), "")


BOILER_MIN_PAGES = 6        # tekrar eden antet ancak bu kadar sayfalı belgede aranır
BOILER_SHARE = 0.4          # satır sayfaların en az bu oranında (ilk 4 satırda) geçiyorsa antet
BOILER_MAX_LEN = 50         # antet satırı kısa olur (logo/firma adı)


def _boiler_key(line: str) -> str:
    """Antet satırı anahtarı: OCR gürültüsüne dayanıklı olsun diye yalnız 3+ harfli sözcükler."""
    return " ".join(re.findall(r"[a-z]{3,}", fold_text(line)))


def _mark_boilerplate(pages: list["_Page"]) -> None:
    n = len(pages)
    if n < BOILER_MIN_PAGES:
        return
    count: dict[str, int] = {}
    for p in pages:
        # yalnız sayfa başındaki kısa satırlar (antet/logo); uzun gövde cümleleri tekrar etse de antet değildir
        for k in {_boiler_key(x) for x in p.lines[:4] if len(x) <= BOILER_MAX_LEN}:
            if len(k) >= 6:
                count[k] = count.get(k, 0) + 1
    keys = {k for k, c in count.items() if c >= max(3, BOILER_SHARE * n)}
    if keys:
        for p in pages:
            p.strip_boilerplate(keys)


_EMAIL_HDR_RX = re.compile(r"^\W*(?:kimden|gonderme tarihi|gonderilen|kime|konu|from|sent|to|subject|date|cc|bilgi)\s*[:;]",
                           re.MULTILINE)
_ADDRESSEE_RX = re.compile(r"\W*(?:sayin|alici|to\b|bill to|buyer|customer|musteri|cari hesap|unvan)")
_EDOC_RX = re.compile(r"\be[ -]?(?:fatura|arsiv|smm|irsaliye|serbest meslek)\b")
_LEGAL_SUFFIX_RX = re.compile(r"\ba\.\s?s\b\.?|\bltd\b|\bsti\b|\blimited\b|\binc\b|\bgmbh\b|\bllc\b|\bcorp\b")


def _issuer(lines: list[str]) -> str:
    """Antet: ilk iki satırda tüzel kişi adı ('Çamlı Körfez … A.Ş.', 'ALTUNA … LTD.ŞTİ.') -> ilk iki sözcük.
    Tablo satırları (rakam ağırlıklı) antet sayılmaz. Taranmış çok belgeli paketlerde yeni belge çoğu zaman yalnız
    farklı bir firmanın antetiyle başlar (başlık satırı yok)."""
    for ln in lines:
        f = fold_text(ln)
        if _ADDRESSEE_RX.match(f):
            return ""   # "SAYIN …", "Alıcı:", "Cari Hesap Unvanı": muhatap / tablo başlığı, düzenleyen değil
        digits = sum(ch.isdigit() for ch in f)
        if digits > 0.2 * max(len(f), 1):
            continue
        m = _LEGAL_SUFFIX_RX.search(f)
        if not m:
            continue
        words = [w for w in re.findall(r"[a-z]{3,}", f[:m.start()])
                 if w not in ("san", "tic", "ins", "ve", "and", "the")]
        if words:
            return " ".join(words[:2])
    return ""


TABLE_DIGIT_RATIO = 0.15   # rakam oranı bunun üstündeki sayfa "tablo sayfası"
TABLE_VOCAB_MIN = 8        # karşılaştırma için sayfa başına en az bu kadar farklı sözcük
TABLE_JACCARD_MAX = 0.10   # aynı tablonun devam sayfaları 0,6–1,0 benzer; bunun altı yeni tablo


def _table_changed(prev: "_Page", cur: "_Page") -> bool:
    """İki tablo sayfası arasında sözcük dağarcığı birden değişiyorsa (fiyat raporu → satış listesi) yeni belge.
    Düz metin sayfalarında ardışık benzerlik zaten düşüktür (0,05–0,2); bu yüzden yalnız tablo sayfalarına uygulanır."""
    if prev.digit_ratio < TABLE_DIGIT_RATIO or cur.digit_ratio < TABLE_DIGIT_RATIO:
        return False
    if len(prev.vocab) < TABLE_VOCAB_MIN or len(cur.vocab) < TABLE_VOCAB_MIN:
        return False
    return len(prev.vocab & cur.vocab) / len(prev.vocab | cur.vocab) < TABLE_JACCARD_MAX


HDR_SIM_MIN = 0.85         # iki sayfanın ilk satırı bu kadar benzerse "tekrar eden tablo başlığı"
HDR_JACCARD_MAX = 0.75     # başlık değişen sayfada sözcük dağarcığı da (müşteri adları paylaşılsa bile) bir miktar farklıysa
HDR_DIGIT_DROP = 0.7       # ve sayfanın rakam oranı tablo sayfasının bu oranına ya da altına düşmüşse (tablo -> liste/metin)


def _table_header_changed(prev2: Optional["_Page"], prev: "_Page", cur: "_Page") -> bool:
    """Her sayfasında aynı sütun başlığı tekrarlanan tablo (satış listesi) bir sayfada başka bir başlıkla/başlıksız
    devam ediyorsa (müşteri listesi) yeni belge. Sözcük dağarcığı hâlâ yakınsa (özet satırlı son sayfa) bölünmez."""
    if prev2 is None or len(prev.first_fold) < 4 or len(prev2.first_fold) < 4:
        return False
    if difflib.SequenceMatcher(None, prev.first_fold, prev2.first_fold).ratio() < HDR_SIM_MIN:
        return False
    if prev.digit_ratio < TABLE_DIGIT_RATIO or prev2.digit_ratio < TABLE_DIGIT_RATIO:
        return False
    if difflib.SequenceMatcher(None, prev.first_fold, cur.first_fold).ratio() >= HDR_SIM_MIN:
        return False
    if len(prev.vocab) < TABLE_VOCAB_MIN or len(cur.vocab) < TABLE_VOCAB_MIN:
        return False
    if cur.digit_ratio > HDR_DIGIT_DROP * prev.digit_ratio:
        return False
    return len(prev.vocab & cur.vocab) / len(prev.vocab | cur.vocab) < HDR_JACCARD_MAX


def _same_issuer(a: str, b: str) -> bool:
    wa, wb = set(a.split()), set(b.split())
    return bool(a.split()[:1] == b.split()[:1] or (wa and wb and len(wa & wb) / len(wa | wb) >= 0.34))


_ENUM_HEADING_RX = re.compile(r"^\s*(?:(?:\d{1,2}(?:\.\d{1,2})*|[IVXLC]{1,5}|[A-Za-z])\s*[.)\-–]|\(\w{1,4}\))\s")
# Ad öbeğinin başı değil, çekimli kullanım (SÖZLEŞMENİN, RAPORDA, FATURAYA ...) -> ara başlık / gövde
# (metin katlanmış: ı->i, ü->u). İyelik eki tek başına (SÖZLEŞMESİ, RAPORU) başlık sayılır.
_CASE_SUFFIX_RX = re.compile(r"^(?:s?[iu])?(?:n?[iu]n|n?d[ea]n?|n?t[ea]n?|y?[ea]|n[ea]|l[ea]r[iu]n?|y?l[ea])$")


def _title_type(ln: str) -> str:
    """Satırdaki belge türü, ancak tür sözcüğü ad öbeğinin başıysa ve ardından başka sözcük gelmiyorsa.

    'KİRA SÖZLEŞMESİ', 'SWIFT ÖDEME DEKONTU', 'COMMERCIAL INVOICE #INV-1', 'BILL OF LADING (B/L No: 1)'
    kabul; 'SÖZLEŞMENİN FESHİ', 'RAPORDA BELİRTİLEN HUSUSLAR' reddedilir.
    """
    f = fold_text(ln)
    for t, rxs in _TYPE_RX.items():
        for rx in rxs:
            for m in rx.finditer(f):
                tail = f[m.end():]
                suffix = re.match(r"[a-z·]*", tail).group()
                if suffix and _CASE_SUFFIX_RX.match(suffix.replace("·", "i")):
                    continue
                rest = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", tail[len(suffix):])
                # ardından gelen her sözcük bir kod/numara olmalı (#INV-1, No:12, 1/2); düz sözcük -> başlık değil
                words = [w for w in rest.split() if len(re.sub(r"[^a-z·]", "", w)) >= 3]
                if any(not re.search(r"[\d#/]", w) for w in words):
                    continue
                return t
    return ""


def _is_title_line(ln: str) -> bool:
    """Kısa, cümle olmayan ve çoğunlukla büyük harfli / başlık düzeninde satır (numaralı ara başlık değil)."""
    s = ln.strip()
    if not s or len(s) > 70 or len(s.split()) > 9 or s.endswith((",", ";")):
        return False
    if _ENUM_HEADING_RX.match(s):
        return False
    letters = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", s)
    if len(letters) < 4:
        return False
    upper = sum(c.isupper() for c in letters) / len(letters)
    words = [w for w in re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü]+", s) if len(w) > 2]
    title_case = bool(words) and sum(w[0].isupper() for w in words) / len(words) >= 0.7
    return upper > 0.6 or title_case


def _cos(a: list[float], b: list[float]) -> float:
    import math

    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def _is_section_divider(p: "_Page") -> bool:
    """Bölüm ayracı sayfası: en çok 3 satır, toplam ≤ 80 karakter; satırlardan biri yalnız 1–3 haneli sayı
    (raporun basılı sayfa no'su) olabilir, geri kalanı bölüm adı ("68 / TAPU KAYIT BELGELERİ")."""
    ls = p.lines
    if not ls or len(ls) > 3 or sum(len(x) for x in ls) > 80:
        return False
    names = [x for x in ls if not re.fullmatch(r"\W*\d{1,3}\W*", x)]
    return bool(names) and len(ls) - len(names) <= 1


def _boundary_score(prev: _Page, cur: _Page, seg_type: str, seg_lang: Optional[str],
                    edge_sim: Optional[float], page_sim: Optional[float],
                    seg_issuer: str = "", short_prev: bool = False,
                    prev2: Optional[_Page] = None) -> tuple[float, list[str]]:
    score, why = 0.0, []
    if _table_changed(prev, cur):
        score += 60   # güçlü kanıt: anlamsal benzerlik (aynı davanın tabloları) bölmeyi engellemesin
        why.append("tablo değişti (sözcük dağarcığı birden farklı)")
    elif _table_header_changed(prev2, prev, cur):
        score += 60
        why.append("tekrarlanan tablo başlığı değişti")
    if cur.issuer and seg_issuer:
        if not _same_issuer(cur.issuer, seg_issuer):
            score += 60   # güçlü kanıt: tek başına böler; benzer içerik (iki liman faturası) engellemesin
            why.append("antet (düzenleyen firma) değişti")
        elif not cur.title_type:
            score -= 20
            why.append("aynı antet")
    titled = bool(cur.title_type)
    # e-Fatura / e-SMM / e-Arşiv başlığı yeni belgedir (aynı firmanın art arda e-belgesi değilse)
    if cur.e_doc and not (prev.e_doc and prev.issuer and cur.issuer and _same_issuer(prev.issuer, cur.issuer)):
        score += 30
        why.append("elektronik belge başlığı (e-Fatura / e-SMM)")
    if titled:
        score += 45
        why.append("başlıkta belge türü")
        # Kapak sayfası: kısa, tutarsız tek sayfa aynı başlıkla açılan sayfadan önce gelir ("DEĞERLEME RAPORU"
        # kapağı + "DEĞERLEME RAPORU" ilk sayfası). Aynı başlığın tekrarı yeni belge değildir.
        if (prev.title_type == cur.title_type and len(prev.lines) <= 10 and not extract_amounts(prev.text)
                and fold_text(prev.title_line) == fold_text(cur.title_line)):
            score -= 60
            why.append("kapak sayfasından sonra aynı başlık")
    elif cur.caps_title:
        score += 15
        why.append("büyük harfli başlık")
    elif cur.boiler_head and (prev.boiler_head or (prev2 is not None and prev2.boiler_head)):
        score -= 40   # aynı antetle süren sayfa (arada antetsiz bir bölüm ayracı olsa bile)
        why.append("tekrar eden antet")
    # Antetli derlemede ("68 / TAPU KAYIT BELGELERİ" ayracı) ayracın duyurduğu bölümün ilk sayfası yeni belge değildir.
    # Bölümün türü: başlıktaki tür, yoksa antetten sonraki ilk satırdaki tür (OCR "TAŞINMAZA AİT TAPU KAYO!" başlık
    # sayılmaz ama türü okunur).
    cur_kind = cur.title_type or cur.head_type
    divider_hit = bool(cur_kind and (cur.boiler_head or (prev2 is not None and prev2.boiler_head))
                       and _is_section_divider(prev) and cur_kind in {t for _, t in types_in(prev.text)})
    if divider_hit:
        score -= 60
        why.append("bölüm ayracının duyurduğu bölüm")
    if titled and seg_type and cur.title_type != seg_type:
        score += 30
        why.append("belge türü değişti")
    # Önceki sayfa belgenin tipik sayfasından çok kısa (bir faturanın son sayfası, tablonun son satırları) ve bu
    # sayfa büyük harfli bir başlıkla açılıyor: önceki belge bitmiş olabilir.
    # (Kısa sayfa bir bölüm ayracıysa bu işaret geçerli değildir: ayraç belgenin sonu değil bölüm başlığıdır.)
    if short_prev and cur.caps_title and not cur.starts_mid_sentence and not cur.continuation and not divider_hit:
        score += 50
        why.append("kısa son sayfadan sonra başlık")
    # ardışık e-posta sayfaları aynı yazışmadır (her e-postanın "Kimden:" satırı yeni belge sayılmasın)
    if prev.email_ish and cur.email_ish:
        score -= 45
        why.append("aynı e-posta yazışması")
    elif cur.email_ish and not prev.email_ish and not cur.starts_mid_sentence:
        score += 50
        why.append("e-posta yazışması başlıyor")
    if cur.continuation:
        score -= 70
        why.append("devam işareti")
    # "e-Fatura Page 1 of 1" gibi küçük harfle başlayan e-belge başlığı ya da yeni antet cümle devamı değildir
    new_issuer = bool(cur.issuer and seg_issuer and not _same_issuer(cur.issuer, seg_issuer))
    if cur.starts_mid_sentence and not cur.e_doc and not new_issuer:
        score -= 45
        why.append("cümle önceki sayfadan sürüyor")
    if cur.footer_num and prev.footer_num and cur.footer_num == prev.footer_num + 1:
        score -= 40
        why.append("sayfa numarası sürekliliği (alt bilgi)")
    if cur.pagenum and prev.pagenum:
        if cur.pagenum[1] == prev.pagenum[1] and cur.pagenum[0] == prev.pagenum[0] + 1:
            score -= 50
            why.append("sayfa numarası sürekliliği")
        elif cur.pagenum[0] == 1:
            score += 30
            why.append("sayfa no 1")
    elif cur.pagenum and cur.pagenum[0] == 1 and cur.pagenum[1] > 0:
        score += 30
        why.append("sayfa no 1")
    elif cur.pagenum and not prev.pagenum and cur.pagenum[0] > 1:
        score -= 30
        why.append("sayfa no > 1")
    if cur.lang and seg_lang and cur.lang != seg_lang:
        score += 25
        why.append("dil değişti")
    if prev.first_fold and cur.first_fold == prev.first_fold and len(prev.first_fold) > 8:
        score -= 60  # her sayfada tekrar eden üst bilgi (rapor/karar başlığı) yeni belge değildir
        why.append("aynı üst bilgi")
    adj = 0.0
    if edge_sim is not None:
        adj += max(-25.0, min(25.0, (0.52 - edge_sim) / 0.17 * 25))
        why.append(f"uç benzerliği {edge_sim:.2f}")
    if page_sim is not None:
        adj += max(-15.0, min(15.0, (0.50 - page_sim) / 0.2 * 15))
    if score >= 60:  # güçlü başlık kanıtı varken konu benzerliği (aynı davanın belgeleri) bölmeyi engellemesin
        adj = max(adj, -10.0)
    score += adj
    return score, why


PageVecs = list[list[list[float]]]  # sayfa -> [son, baş, tüm] vektörleri


def _embed_texts(pages: list[_Page]) -> list[str]:
    texts: list[str] = []
    for p in pages:
        t = p.text.strip() or "-"
        texts += [t[-500:], t[:500], t[:2000]]
    return texts


def _embed_page_groups(groups: list[list[_Page]],
                       available: Optional[bool] = None) -> Optional[list[PageVecs]]:
    """Birden çok belgenin sayfalarını TEK embed çağrısıyla vektörler; Ollama yoksa None.

    Belge başına ayrı çağrı, analiz modeliyle gömme modeli arasında gereksiz model
    değişimlerine yol açıyordu.
    ``available`` verilirse ``ollama_client.is_available()`` yeniden çağrılmaz (Ö5: çalışma
    başında bir kez ölçülen sonuç kullanılır, zaman/soğuk-model kaynaklı fark oluşmaz).
    """
    if not groups:
        return []
    try:
        if available is None:
            available = ollama_client.is_available()
        if not available:
            return None
        texts = [t for pages in groups for t in _embed_texts(pages)]
        vecs = ollama_client.embed(texts)
    except (ollama_client.OllamaUnavailableError, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, ollama_client.OllamaTimeoutError):
            log.warning("Yerel yapay zekâ yanıt vermedi; kural tabanlı bölme ile devam edildi (%s)", gizli_hata(exc))
        else:
            log.info("Gömme kullanılamadı: %s", gizli_hata(exc))
        return None
    # D7b: model istenenden AZ vektör döndürürse eksik dilimler boş liste olur ve bölme
    # sırasında ``emb[i][0]`` IndexError verirdi. Böyle bir yanıtta gömme hiç kullanılmaz
    # (gömmesiz yol), yani sonuç Ollama'nın hiç olmadığı durumla aynı kalır.
    beklenen = sum(len(pages) for pages in groups) * 3
    if not isinstance(vecs, list) or len(vecs) < beklenen:
        log.warning("Gömme yanıtı eksik: %s/%s vektör geldi; gömmesiz yola dönülüyor.",
                    len(vecs) if isinstance(vecs, list) else "0", beklenen)
        return None
    out: list[PageVecs] = []
    pos = 0
    for pages in groups:
        out.append([vecs[pos + i * 3:pos + (i + 1) * 3] for i in range(len(pages))])
        pos += len(pages) * 3
    return out


def _embed_pages(pages: list[_Page]) -> Optional[PageVecs]:
    res = _embed_page_groups([pages])
    return res[0] if res else None


def _llm_decide(prev: _Page, cur: _Page) -> Optional[tuple[bool, float]]:
    prompt = (
        "İki ardışık sayfa var. İkinci sayfa YENİ BİR BELGENİN başlangıcı mı, yoksa ilk sayfanın devamı mı? "
        "Bir raporun ya da dilekçenin içindeki ara başlıklar (DEĞERLENDİRME, SONUÇ, AÇIKLAMALAR vb.) yeni belge "
        "DEĞİLDİR; yeni belge ancak farklı bir belge (başka bir rapor, fatura, sözleşme, yazı) başlıyorsa vardır.\n"
        f"SAYFA A (son kısım):\n{prev.text[-400:]}\n\nSAYFA B (baş kısım):\n{cur.text[:400]}\n\n"
        'Yalnızca JSON: {"new_document": true|false, "confidence": 0-100}'
    )
    try:
        data = ollama_client.generate_json(prompt, model=ollama_client.active_verify_model())
        return bool(data.get("new_document")), max(0.0, min(100.0, float(data.get("confidence", 70))))
    except (ollama_client.OllamaUnavailableError, ValueError, TypeError, AttributeError) as exc:
        log.info("LLM hakemliği atlandı: %s", gizli_hata(exc))
        return None


# --------------------------------------------------------------------------- #
# Ana API
# --------------------------------------------------------------------------- #


def _clean_title(line: str) -> str:
    t = normalize_text(line)
    t = re.sub(r"[(\[﴾]\s*(?:sayfa|page)\s*\d+\s*(?:/|of)\s*\d+\s*[)\]﴿]", "", t, flags=re.I)
    t = re.sub(r"[(\[﴾]\s*(?:devam|continued)\s*[)\]﴿]", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -:")[:120]


def _heuristic_summary(lines: list[str], title: str) -> str:
    body = [ln for ln in lines if _clean_title(ln) != title]
    return " ".join(body[:3])[:220]


def _doc_pages(doc: ClientDocument) -> tuple[list[str], list[_Page]]:
    n = doc.page_count or len(doc.pages)
    texts = [doc.pages[i].text if i < len(doc.pages) else "" for i in range(n)]
    pages = [_Page(t) for t in texts]
    _mark_boilerplate(pages)
    return texts, pages


_NO_EMB = object()


def auto_split_compound_pdf(doc: ClientDocument, use_llm: bool = True,
                            embeddings: Optional[PageVecs] | object = _NO_EMB,
                            llm_budget: Optional[list[int]] = None,
                            collect_candidates: Optional[list] = None,
                            llm_allowed_pages: Optional[set[int]] = None,
                            llm_available: Optional[bool] = None,
                            sayfalar: Optional[tuple[list[str], list[_Page]]] = None) -> list[DocumentSegment]:
    """Sayfa sınırlarını analiz edip belgeyi mantıksal segmentlere böler (Karar 1). Doc'u değiştirmez.

    ``embeddings`` verilirse (segment_all toplu hesaplar) yeniden gömme çağrısı yapılmaz.
    Segment özeti sezgiseldir: LLM özeti, eşleştirmeye katkısı az olup belge başına
    onlarca saniye sürdüğü için kaldırıldı.

    Hakem (LLM) bütçesi için üç opsiyonel parametre (hepsi varsayılan ``None`` = eski davranış):
    ``collect_candidates`` — verilirse hakem HİÇ çağrılmaz; belirsiz bantta kalan her sınır için
    ``(sayfa_indeksi, skor)`` eklenir (1. geçiş, planlama için), mevcut gömme vektörleri kullanılır;
    ``llm_allowed_pages`` — verilirse hakem YALNIZ bu sayfa indekslerinde çağrılır, ``llm_budget``
    yok sayılır (2. geçiş); ``llm_available`` — çalışma başında bir kez ölçülen Ollama erişilebilirliği
    (verilmezse burada ölçülür: geriye dönük uyumlu); ``sayfalar`` — ``_doc_pages(doc)`` sonucu
    (``segment_all`` belge başına BİR KEZ üretip iki geçişe ve gömmeye aynen verir; ``_Page`` salt okunurdur).
    """
    texts, pages = sayfalar if sayfalar is not None else _doc_pages(doc)
    n = len(pages)
    if n <= 0:
        return []

    if embeddings is _NO_EMB:
        emb = _embed_pages(pages) if n > 1 else None
    else:
        emb = embeddings  # type: ignore[assignment]
    llm_ok = False
    if use_llm:
        if llm_available is not None:
            llm_ok = bool(llm_available)   # çalışma başında bir kez ölçüldü (Ö5), yeniden sorulmaz
        else:
            try:
                llm_ok = ollama_client.is_available()
            except Exception:  # noqa: BLE001
                llm_ok = False

    starts = [0]
    confs: dict[int, float] = {}   # sınır i (i-1 | i) -> karar güveni
    budget = llm_budget if llm_budget is not None else [LLM_SPLIT_PER_RUN]
    doc_calls = 0
    seg_type, seg_lang = pages[0].dtype, pages[0].lang
    seg_issuer = pages[0].issuer
    plen = [len(p.text.strip()) for p in pages]
    for i in range(1, n):
        edge = page_sim = None
        if emb:
            edge = _cos(emb[i - 1][0], emb[i][1])
            page_sim = _cos(emb[i - 1][2], emb[i][2])
        prev_len = plen[i - 1]
        before = plen[max(0, i - 5):i - 1]   # önceki sayfanın öncesindeki en çok 4 sayfa: yerel tipik uzunluk
        short_prev = (n >= 8 and len(before) >= 2 and prev_len < 900
                      and prev_len < 0.3 * (sum(before) / len(before)))
        prev2 = pages[i - 2] if i >= 2 else None
        score, _ = _boundary_score(pages[i - 1], pages[i], seg_type, seg_lang, edge, page_sim, seg_issuer, short_prev,
                                   prev2)
        is_new = score >= SPLIT_THRESHOLD
        conf = min(100.0, abs(score - SPLIT_THRESHOLD) * 2 + 50)
        structural = bool(pages[i].title_type or pages[i].caps_title or
                          (pages[i].email_ish and not pages[i - 1].email_ish) or
                          (pages[i].pagenum and pages[i].pagenum[0] == 1) or
                          (pages[i].issuer and seg_issuer and not _same_issuer(pages[i].issuer, seg_issuer)) or
                          _table_changed(pages[i - 1], pages[i]) or
                          _table_header_changed(prev2, pages[i - 1], pages[i]))
        if not structural and is_new:
            is_new = False  # yalnızca anlam benzerliğine dayanarak sayfa ayrılmaz (uzun dilekçeler yanlış bölünüyordu)
        # Hakemlik yalnız güçlü yapısal ipucunda (başlıkta belge türü, sayfa no 1, e-belge başlığı) çağrılır:
        # büyük harfli satır + dil değişimi (taranmış tablolarda OCR gürültüsü) ve antet değişimi (kural zaten
        # güvenilir; iki benzer fatura modeli ayırt edemiyor) hakem konusu değildir.
        digit_ratio = sum(ch.isdigit() for ch in pages[i].text) / max(len(pages[i].text), 1)
        strong = bool((pages[i].title_type and pages[i].title_type != seg_type) or pages[i].e_doc
                      or (pages[i].pagenum and pages[i].pagenum[0] == 1)   # aynı türün başlığı tekrarı = devam
                      or (pages[i].caps_title and digit_ratio < 0.12))     # rakam ağırlıklı tablo sayfası değil
        in_band = bool(structural and strong and max(AMBIGUOUS_BAND[0], LLM_SPLIT_MIN_SCORE) <= score < AMBIGUOUS_BAND[1])
        if collect_candidates is not None:
            # 1. geçiş: hakem çağrılmaz, yalnız belirsiz banttaki aday sınır toplanır.
            if in_band:
                collect_candidates.append((i, score))
        elif llm_allowed_pages is not None:
            # 2. geçiş (planlı): hakem yalnız bu belgeye planda ayrılan sayfalarda çağrılır;
            # bütçe listesi yok sayılır. Cevap None gelirse sezgisel karar korunur ve ayrılan hak
            # başka adaya/belgeye KAYDIRILMAZ (Ö4 — sıra bağımsızlığı bozulmasın).
            if in_band and llm_ok and i in llm_allowed_pages:
                verdict = _llm_decide(pages[i - 1], pages[i])
                if verdict is not None:
                    is_new, conf = verdict[0], verdict[1]
        elif llm_ok and in_band and doc_calls < LLM_SPLIT_PER_DOC and budget[0] > 0:
            doc_calls += 1
            budget[0] -= 1
            verdict = _llm_decide(pages[i - 1], pages[i])
            if verdict is not None:
                is_new, conf = verdict[0], verdict[1]
        confs[i] = round(max(0.0, min(100.0, conf)), 1)
        if is_new:
            starts.append(i)
            seg_type, seg_lang = pages[i].dtype or "", pages[i].lang
            seg_issuer = pages[i].issuer
        else:
            seg_issuer = seg_issuer or pages[i].issuer
            seg_type = seg_type or pages[i].dtype
            seg_lang = seg_lang or pages[i].lang

    ends = [s - 1 for s in starts[1:]] + [n - 1]
    is_virtual = len(starts) > 1
    segments: list[DocumentSegment] = []
    for a, b in zip(starts, ends):
        seg_text = "\n".join(texts[a:b + 1])
        dtype, tline = detect_doc_type(texts[a]) if texts[a].strip() else ("", "")
        if not dtype:
            dtype = detect_doc_type(seg_text)[0]
        title = _clean_title(tline) or (dtype or doc.original_name)
        lines = _lines(seg_text)
        summary = _heuristic_summary(lines, title)
        relevant = [confs[i] for i in range(a, b + 2) if i in confs and (i == a or i == b + 1 or a < i <= b)]
        segments.append(DocumentSegment(
            document_id=doc.id, source_file=doc.original_name, page_start=a, page_end=b, doc_type=dtype,
            title=title, summary=summary,
            language=detect_language(seg_text) if seg_text.strip() else doc.language,
            detected_dates=extract_dates(seg_text), detected_amounts=extract_amounts(seg_text),
            split_confidence=min(relevant) if relevant else 100.0, is_virtual=is_virtual,
        ))
    return segments


def _split_doc_key(doc: ClientDocument) -> tuple[str, str]:
    """Sıradan BAĞIMSIZ belge anahtarı: içerik özeti (``sha256``) + dosya adı.

    Liste sırası, ``doc.id`` (uuid) veya bellek adresi asla kullanılmaz; böylece aynı belge kümesi
    farklı sırayla verildiğinde hakem planı aynı çıkar. Dosya adı ikinci bileşen olarak durur:
    aynı ``sha256`` değerini paylaşan (ör. yer tutucu) belgeler birbirine karışmasın.

    Not (D7a): plan anahtarına ``segment_all`` belgenin çalışma içindeki sırasını ÜÇÜNCÜ bileşen
    olarak ekler; böylece aynı ``sha256`` + aynı adı taşıyan iki farklı belgenin adayları
    birbirini ezmez.
    """
    return (doc.sha256 or "", doc.original_name)


def _plan_split_candidates(candidates: dict[tuple[str, str, int], list[tuple[int, float]]]
                           ) -> dict[tuple[str, str, int], set[int]]:
    """Hakem bütçesini içerik tabanlı PLANLA: hangi belgenin hangi sayfa sınırında LLM çağrılacak.

    Adaylar tek listede ``(|skor - bant merkezi|, belge_anahtari, sayfa_indeksi)`` ile sıralanır:
    en belirsiz (bant merkezine en yakın) sınır önce gelir; eşitlikler içerik anahtarı ve sayfa
    indeksiyle deterministik bozulur. Belge başına en çok ``LLM_SPLIT_PER_DOC``, toplam en çok
    ``LLM_SPLIT_PER_RUN`` aday seçilir. Girdi sırası sonucu DEĞİŞTİRMEZ (K1/K2/Ö1/Ö3).

    Anahtarın üçüncü bileşeni, belgenin çalışma içindeki sırasıdır (D7a): aynı ``sha256`` ve aynı
    dosya adını paylaşan iki FARKLI belgenin adayları böylece birbirini ezmez; her belge kendi
    planını alır. Adları farklı belgelerde sıralama yine ada göre bozulduğu için sıra bağımsızlığı
    korunur.
    """
    merkez = (AMBIGUOUS_BAND[0] + AMBIGUOUS_BAND[1]) / 2   # bant merkezi sabit yazılmaz (D7a)
    hepsi = sorted((abs(skor - merkez), anahtar, sayfa)
                   for anahtar, adaylar in candidates.items() for sayfa, skor in adaylar)
    plan: dict[tuple[str, str], set[int]] = {}
    secilen = 0
    for _uzaklik, anahtar, sayfa in hepsi:
        if secilen >= LLM_SPLIT_PER_RUN:
            break
        sayfalar = plan.setdefault(anahtar, set())
        if len(sayfalar) >= LLM_SPLIT_PER_DOC:
            continue
        sayfalar.add(sayfa)
        secilen += 1
    return plan


def segment_all(docs: list[ClientDocument], use_llm: bool = True,
                progress: Optional[Callable[[int, int, str], None]] = None) -> list[ClientDocument]:
    """Sayfa taşıyan her belge için ``doc.segments`` doldurur (ZIP/EML/MSG kapsayıcıları atlanır).

    Çok sayfalı tüm belgelerin gömmeleri tek çağrıda alınır. Ollama erişilebilirliği çalışma
    başında BİR KEZ ölçülür ve tüm belgelere aynen geçirilir (Ö5). Hakem bütçesi iki geçişte
    içerik tabanlı planlanır: (1) LLM'siz aday toplama, (2) plana göre hakem kararı. Böylece aynı
    belge kümesi hangi dosya sırasıyla verilirse verilsin aynı parçalara bölünür (K1/K2/Ö1/Ö3).
    """
    targets = [d for d in docs
               if d.file_type != FileType.ZIP and d.page_count > 0]
    sayfalar_by_id = {d.id: _doc_pages(d) for d in targets}   # belge başına bir kez (langdetect/regex pahalı)
    multi = [d for d in targets if len(sayfalar_by_id[d.id][1]) > 1]
    try:
        servis_var = bool(ollama_client.is_available())
    except Exception:  # noqa: BLE001
        servis_var = False
    vecs = _embed_page_groups([sayfalar_by_id[d.id][1] for d in multi], available=servis_var) if multi else []
    emb_by_id: dict[str, Optional[PageVecs]] = {
        d.id: (vecs[i] if vecs else None) for i, d in enumerate(multi)}
    # D7a: aynı (sha256, ad) taşıyan ikiz belgelerin adayları birbirini ezmesin diye
    # belgenin çalışma içindeki sırası plan anahtarına eklenir.
    multi_sira: dict[str, int] = {d.id: i for i, d in enumerate(multi)}

    # 1. geçiş: hakemsiz, ucuz — her belgenin belirsiz banttaki aday sınırları toplanır.
    plan: dict[tuple[str, str, int], set[int]] = {}
    if use_llm and servis_var and multi:
        adaylar: dict[tuple[str, str, int], list[tuple[int, float]]] = {}
        for doc in multi:
            toplanan: list[tuple[int, float]] = []
            try:
                auto_split_compound_pdf(doc, use_llm=False, embeddings=emb_by_id.get(doc.id),
                                        collect_candidates=toplanan, sayfalar=sayfalar_by_id[doc.id])
            except Exception as exc:  # noqa: BLE001
                log.warning("Aday toplama hatası %s: %s", doc.original_name, gizli_hata(exc))
                continue
            if toplanan:
                adaylar[_split_doc_key(doc) + (multi_sira[doc.id],)] = toplanan
        plan = _plan_split_candidates(adaylar) if adaylar else {}
        if plan:
            log.info("Hakem planı: %d belge, %d sınır (belge başına <=%d, çalışma başına <=%d)",
                     len(plan), sum(len(s) for s in plan.values()), LLM_SPLIT_PER_DOC, LLM_SPLIT_PER_RUN)

    planli = bool(plan)
    yedek_butce = [LLM_SPLIT_PER_RUN]   # plan yoksa (aday da yoksa) eski davranış korunur
    for i, doc in enumerate(targets, 1):
        started = time.perf_counter()
        if planli:
            sira = multi_sira.get(doc.id)
            izinli: Optional[set[int]] = (
                plan.get(_split_doc_key(doc) + (sira,), set()) if sira is not None else set())
        else:
            izinli = None
        try:
            doc.segments = auto_split_compound_pdf(
                doc, use_llm=use_llm, embeddings=emb_by_id.get(doc.id),
                llm_budget=None if planli else yedek_butce,
                llm_allowed_pages=izinli,
                llm_available=servis_var, sayfalar=sayfalar_by_id[doc.id])
        except Exception as exc:  # noqa: BLE001
            log.warning("Bölme hatası %s: %s", doc.original_name, gizli_hata(exc))
            doc.errors.append(f"Bölme hatası: {exc}")
        else:
            parts = ", ".join(f"s.{s.page_range[0]}-{s.page_range[1]} {s.doc_type or '?'}" for s in doc.segments)
            log.info("Bölme: %s -> %d parça (%s) %.1f sn", doc.original_name, len(doc.segments), parts,
                     time.perf_counter() - started)
        if progress:
            progress(i, len(targets), doc.original_name)
    return docs




