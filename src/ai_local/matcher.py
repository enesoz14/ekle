"""Ek <-> belge segmenti eşleştirme motoru (Karar 3): MatchResult + açıkta kalanlar.

Aday = ClientDocument.segments (tüm dosya değil). Puan 0-100, yalnızca "uygulanabilir" bileşenler üzerinden
normalize edilir (ekte tarih/tutar yoksa o bileşen puanı etkilemez):

    tarih örtüşmesi 25 | tutar (tek ya da toplam) 30 | belge türü 35 | başlık sözcükleri 15 | gömme benzerliği 10

* Ek kimliği (PetitionAnnex.id) ile eşleştirilir; mükerrer EK-1 durumunda iki ayrı ek ayrı aday olur.
  ``numbering`` (annex.id -> numara; ör. ``plan_renumbering`` çıktısı) verilirse çıktı numaraları onunla yazılır.
* Bir segment en fazla bir eke girer. Bir ek, ikinci/üçüncü belgeyi yalnızca başlığı çoğul/çoklu belge
  ima ediyorsa (Faturalar, iki adet ...), tutar toplamı eşleşmesi varsa ya da skor >= 90 ise alır.
* Ollama yoksa (ya da ``use_llm=False``) gömme ve LLM adımları atlanır.
"""

from __future__ import annotations

import itertools
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from src.ai_local import ollama_client
from src.gunluk_maske import gizli, gizli_hata
from src.ai_local.document_splitter import (
    RELATED_TYPES,
    _PETITION_TITLE_RX,
    _TYPE_RX,
    DOC_TYPES,
    dilekce_bicimli,
    extract_amounts,
    extract_dates,
    fold_text,
    kw_regex,
    parse_amount_value,
    segment_all,
    types_in,
    format_amount,
)
from src.models.schemas import (
    ClientDocument,
    DocumentSegment,
    FileType,
    MatchEvidence,
    MatchingReport,
    MatchResult,
    PetitionAnalysis,
    PetitionAnnex,
    UnmatchedDocument,
)

log = logging.getLogger(__name__)

W_DATE, W_AMOUNT, W_TYPE, W_TOKENS, W_EMB = 25.0, 30.0, 35.0, 15.0, 10.0
W_EMB_RANK = 12.0
EMB_RANK_MARGIN = 0.02
# Dosya adı yalnızca örtüşme varsa hesaba katılır (IMG_9921.pdf gibi anlamsız adlar ceza almaz).
W_FILE = 30.0
_FILE_STOP = {"hukuki", "prof", "dilekce", "tarihli", "ekinde", "sunulan", "belge",
                                  "belgesi", "scan", "tarama", "image", "kopya", "son", "yeni"}
SUM_MATCH_FACTOR = 0.85
# Dosya adındaki açık ek etiketi ("Ek-5 7 Ağustos 2013.pdf", "Ek - 5 ...", "EK 5 ..."): avukatın kendi etiketi,
# başlık sözcüklerinden daha kesin kanıttır. Aynı etiketi taşıyan birden çok dosya aynı eke girer (K12 / 3.6:
# 8 sicil gazetesi sayfası "Ek 5" idi ama ortak özel adlar "yaygın sözcük" sayılıp elendiği için hiçbiri eşleşmedi).
W_FILE_NO = 100.0
FILE_NO_FLOOR = 75.0   # çelişki (tür uyuşmazlığı) yoksa dosya adı etiketi puanı en az bu değere çıkarır
_FILE_NO_RX = re.compile(r"(?<![a-z0-9])ek(?![a-z])[\s._:-]*(?:no\.?[\s._:-]*)?(\d{1,3})(?!\d)")


def _file_annex_no(name: str) -> Optional[int]:
    """Dosya adındaki ek numarası ("Ek-5", "Ek - 5", "EK 5", "ek5"); yoksa ya da çelişkiliyse (Ek-1 ve Ek-2) None."""
    stem = fold_text(re.sub(r"\.[A-Za-z0-9]{2,5}$", "", name.replace("\\", "/").rsplit("/", 1)[-1]))
    nums = {int(n) for n in _FILE_NO_RX.findall(stem)}
    return nums.pop() if len(nums) == 1 else None


# Kimlik bilgisi (başlık, tarih) belgenin başında aranır; yalnızca gövdede geçmesi zayıf kanıttır.
# (Başka belgeleri sayan uzun bir dilekçe, o belgelerin yerine eşleşmesin.)
HEAD_CHARS = 1800
BODY_ONLY_FACTOR = 0.3
DATE_NEAR_DAYS = 1         # belge başındaki tarih atıftaki tarihten en çok bu kadar gün farklıysa kısmi uyum
DATE_NEAR_FACTOR = 0.5
# Gösterilen güven = kanıt puanı + rakiplerden ayrışma payı. Kanıt puanı "kaç ipucu tuttu"yu ölçer; asıl hata
# kaynağı ise birbirine yakın iki aday. Tek güçlü aday (EK-8: %67'ye karşı ikinci aday %10) kesindir.
SCATTER_MIN_ANNEXES = 3
SCATTER_MIN_PAGES = 20
UNTYPED_TYPE_WEIGHT = 0.3  # türü tanınmayan belgede tür kanıtının payda ağırlığı
ABSORB_MIN = 0.01     # bitişik parça birleştirme (22.10 sıkılaştırma geri alındı: rapor devam parçaları açıkta kalıyordu)
ABSORB_MARGIN = 0.0
ABSORB_OWN_EVIDENCE = 10.0   # komşunun türden başka en az bu ağırlıkta kendi kanıtı olmalı
BRIDGE_MIN = 30.0     # güçlü komşusu olan zayıf (ABSORB_MIN altı) ara parça için alt sınır
WINNER_MIN = 45.0
WINNER_MARGIN = 10.0
PLURAL_RUN_MIN = 40.0   # çoğul eke bitişik aynı türden parçanın o ekteki en düşük puanı
MARGIN_GAIN = 0.75
MARGIN_CAP = 40.0
CONF_MAX = 99.0
# Dilekçede alıntılanan görselin OCR metni: ardışık 3'lü sözcük dizileri olarak aranır (birebir alıntı).
# Tek tek sözcükler yetmez: bilirkişi raporları aynı tespitleri tekrarlar.
W_QUOTE = 100.0
QUOTE_MIN_WORDS = 12


W_PARA = 40.0
PARA_TIE_RATIO = 0.75# güçlü rakip: en yüksek paragraf gücünün bu oranını aşan ek
FULL_DF_MIN_CANDS = 12 # az adayda "yaygınlık" istatistiği anlamlı değil
FULL_DF_MAX = 0.4     # sözcük tüm adayların bu oranından fazlasının metninde geçiyorsa ayırt edici değil
PARA_IDF_FULL = 1.0  # ayırt edici sözcük eşleşmelerinin toplam ağırlığı bu değere ulaşınca paragraf kanıtı tam
W_CASENO = 45.0
# Esas / karar / sorgu numarası: "2018/1234 E.", "E. 2018/1234", "2019/45678 Esas", "2017/345"
_CASENO_RX = re.compile(r"(?<![\d/])((?:19|20)\d{2})\s*/\s*(\d{1,6})(?![\d/])")


def _case_numbers(text: str) -> set[str]:
    return {f"{y}/{int(n)}" for y, n in _CASENO_RX.findall(text or "")}


_OWN_CASENO_LINE_RX = re.compile(r"^\W*(?:esas|karar|dosya)\s*(?:no|numarasi|sayisi)?\b", re.I)


def _own_case_numbers(text: str) -> set[str]:
    """Belgenin kendi künyesi: ilk satırlardaki "Esas No: 2011/1234", "Karar No: 2014/5678" satırları
    (gövdede anılan alt derece / başka dosya numaraları hariç)."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()][:15]
    return {n for ln in lines if _OWN_CASENO_LINE_RX.match(fold_text(ln)) for n in _case_numbers(ln)}


W_TIME = 25.0
_TIME_RX = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?::\d\d)?\s*(am|pm|a\.m\.|p\.m\.)?(?![\d])", re.I)


def _times(text: str) -> set[str]:
    """'18:10', '18:10:03', '6:10 PM' -> {'18:10'} (e-posta saatleri ile dilekçedeki 'saat 18:10')."""
    out = set()
    for h, m, ap in _TIME_RX.findall(text or ""):
        h = int(h)
        if ap and ap.lower().startswith("p") and h < 12:
            h += 12
        if ap and ap.lower().startswith("a") and h == 12:
            h = 0
        out.add(f"{h:02d}:{m}")
    return out


_ACRONYM_RX = re.compile(r"\b[A-ZÇĞİÖŞÜ]{3,6}\b")
_ACRONYM_STOP = {"EK", "TL", "TCK", "TBK", "TTK", "HMK", "CMK", "BKZ", "VE", "İLE", "A.Ş", "LTD", "ŞTİ", "SAYIN",
                 "DAVA", "DAVACI", "DAVALI", "KONU", "NOT"}


def _acronyms(text: str) -> set[str]:
    """Dilden bağımsız kısaltmalar: GBP, USD, HSBC, SWIFT (Türkçe dilekçe <-> İngilizce e-posta köprüsü)."""
    return {fold_text(w) for w in _ACRONYM_RX.findall(text or "") if w not in _ACRONYM_STOP}
# Dilekçelerde her yerde geçen, belge ayırt etmeyen sözcükler (katlanmış)
_PARA_STOP = {"muvekkilimiz", "muvekkilimize", "muvekkilimizin", "muvekkil", "davali", "davalinin", "davaci",
              "tarafindan", "tarafimizca", "olarak", "ancak", "ayrica", "ilgili", "belirtilmistir", "gonderilen",
              "edilmistir", "yapilmis", "olmustur", "oldugu", "olan", "uzere", "nedeniyle", "itibariyle", "ettigi",
              "bulunan", "verilen", "durum", "durumu", "hususu", "konusu", "sayin", "mahkeme", "mahkemenizce",
              "dilekce", "dilekcemiz", "dilekcemize", "edilen", "bilgi", "uzerine", "sonra", "once", "tarihinde",
              "gelen", "yeralan", "kayitlarinda", "ekinde", "ekte"}


def _annex_text(annex: PetitionAnnex) -> str:
    from src.models.schemas import ReferenceKind

    ctx = " ".join(r.context for r in annex.references if r.kind != ReferenceKind.NATURAL_LANGUAGE)
    return f"{annex.title} {ctx}"


def _annex_case_numbers(annex: PetitionAnnex) -> set[str]:
    return _case_numbers(_annex_text(annex))


def _annex_case_pairs(annex: PetitionAnnex) -> list[str]:
    """Ayrı kararları ayırt etmek için yalnızca 'E.' (esas) numaraları: '2018/1234 E.', 'E. 2019/45678'."""
    t = _annex_text(annex)
    esas = re.findall(r"((?:19|20)\d{2}/\d{1,6})\s*E\b|\bE\.?\s*((?:19|20)\d{2}/\d{1,6})", t)
    return sorted({x or y for x, y in esas})


def _multi_citation(annex: PetitionAnnex) -> bool:
    """Aynı ek numarasına farklı yerlerde, farklı içerikle atıf yapılmış mı? (ör. iki ayrı tarihli e-posta için
    'EK-5') Öyleyse ek birden fazla belge içerebilir; aynı belge olduğu ön kabulü yapılmaz."""
    from src.models.schemas import ReferenceKind
    from src.parsers.petition_analyzer import parse_dates

    refs = [r for r in annex.references if r.kind == ReferenceKind.INLINE_TAG]
    if len(refs) < 2:
        return False
    sigs = []
    for r in refs:
        txt = re.sub(r"(?i)\b(?:ek|bkz)\b[-.:\s]*\d*", " ", r.context)
        sigs.append(({w for w in re.findall(r"[a-z]{5,}", fold_text(txt)) if w not in _PARA_STOP},
                     set(parse_dates(txt))))
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            (va, da), (vb, db) = sigs[i], sigs[j]
            if da and db and not (da & db):
                return True  # farklı tarihli belgeler
            if va and vb and len(va & vb) / len(va | vb) < 0.25:
                return True  # cümleler bambaşka şeyler anlatıyor
    return False


def _para_vocab(annex: PetitionAnnex) -> set[str]:
    """Atfın yapıldığı cümlelerdeki ayırt edici sözcükler (≥5 harf, sık dilekçe sözcükleri hariç)."""
    from src.models.schemas import ReferenceKind

    text = " ".join(r.context for r in annex.references if r.kind == ReferenceKind.INLINE_TAG)
    text = re.sub(r"(?i)\b(?:ek|bkz)\b[-.:\s]*\d*", " ", text)
    words = {w for w in re.findall(r"[a-z]{5,}", fold_text(text)) if w not in _PARA_STOP and w not in _STOP_TOKENS}
    return words | _acronyms(text)


def _title_from_sentence(annex: PetitionAnnex) -> bool:
    """Başlık, delil listesinden ya da etiketin yanındaki açıklamadan değil, atfın ÖNÜNDEKİ cümleden mi çıktı?
    Öyleyse başlık zayıf bir özettir; cümlenin geri kalanı (atıf paragrafı) da kanıt olarak kullanılır."""
    from src.models.schemas import ReferenceKind

    if annex.in_evidence_list or any(r.kind == ReferenceKind.EVIDENCE_LIST for r in annex.references):
        return False
    ft = fold_text(re.sub(r"^\d{1,2}[./]\d{1,2}[./]\d{4}\s+tarihli\s+", "", annex.title))
    for r in annex.references:
        if r.kind != ReferenceKind.INLINE_TAG:
            continue
        pos = r.context.find(r.raw_text)
        if pos >= 0 and ft and ft.split(" (")[0] in fold_text(r.context[:pos]):
            return True
    return False


def _grams(text: str, n: int = 3) -> set[str]:
    w = re.findall(r"[a-z0-9]{2,}", fold_text(text or ""))
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def _quote_vocab(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", fold_text(text or "")) if w not in _STOP_TOKENS}
EXTRA_DOC_MIN_SCORE = 90.0
_STOP_TOKENS = {"tarihli", "tarih", "icin", "ile", "olan", "adet", "belge", "belgesi", "burada", "dilekce",
                "ekinde", "sunulan", "iliskin", "ilgili", "nedeniyle", "tarafindan", "note",
                # akademik künyelerin ortak sözcükleri: her makalede geçer, makaleleri birbirinden ayırmaz
                "prof", "universitesi", "fakultesi", "dergisi", "hukuku", "hukuk", "cilt", "sayi",
                # delil listesi kalıpları ("… sayılı dosyası (celbini talep ederiz)", "… gösterir belgeler"):
                # mahkeme/icra dosyalarını esas numarası ayırt eder, bu sözcükler her yerde geçer
                "sayili", "ederiz", "celbini", "talep", "gosterir", "bilgi", "dosyasi", "dosyalari", "asliye",
                "ticaret", "mahkemesi", "mahkemesinin", "dairesi", "dairesinin", "ilgili", "kapsaminda"}
_CASE_REF_TYPES = {"E-posta", "Kesinleşme Şerhi", "Tebliğ Mazbatası"}   # esas no'yu kimlik değil atıf olarak taşır
W_AUTHOR = 35.0
# Künyenin başındaki yazar: "Prof. Dr. Şeref Ertaş, …", "Ozan Tok, …", "Deniz Örnek, …"
_AUTHOR_RX = re.compile(r"^\s*(?:(?:Prof|Doç|Dr|Av|Yrd|Öğr|Doc)\.?\s*)*"
                        r"((?:[A-ZÇĞİÖŞÜ][a-zçğıöşü]+\s+){1,2}[A-ZÇĞİÖŞÜ][a-zçğıöşü]+)\s*,")


def _author_surname(title: str) -> str:
    m = _AUTHOR_RX.match(title or "")
    if not m or types_in(m.group(1)):
        return ""
    return fold_text(m.group(1).split()[-1])
_PLURAL_CUES = (re.compile(r"\b(iki|uc|dort|bes|alti|yedi|\d+)\s+adet\b"), re.compile(r"\bcok\s+sayida\b"),
                re.compile(r"\bbirden\s+fazla\b"), re.compile(r"\bbelgeler\b"), re.compile(r"\bevraklar\b"),
                re.compile(r"\bekleri(yle|ile)?\b"), re.compile(r"\bve\s+ekleri\b"),
                re.compile(r"\byazismalar\b"), re.compile(r"\b(?:yazisma|e-?posta)\s+kayitlari\b"),
                # "… yazısı ile bu yazı ekinde yer alan … Beyannamesi ile … Alındısı" (tek ekte birden çok belge)
                re.compile(r"\b(?:yazi|yazinin|yazisi)\s+ekinde\b"), re.compile(r"\bekinde\s+yer\s+alan\b"),
                # "emsal fatura örnekleri" (farklı firmaların faturaları + karşılaştırma tablosu)
                re.compile(r"\b(?:ornekleri|suretleri|nushalari|kopyalari)\b"))
# Birden çok FARKLI belgeyi sayan ek ("yazısı ile bu yazı ekinde yer alan … Beyannamesi ile … Alındısı", "X ve ekleri"):
# tutar belgelerden yalnız birinde geçer, tutmaması öbür üyeler için aleyhte kanıt sayılmaz. Aynı türden örnekler
# ("fatura örnekleri", "faturalar") bu kapsama GİRMEZ: orada her üyenin kendi tutarı vardır.
_MIXED_CUES = (re.compile(r"\b(?:yazi|yazinin|yazisi)\s+ekinde\b"), re.compile(r"\bekinde\s+yer\s+alan\b"),
               re.compile(r"\bve\s+ekleri\b"), re.compile(r"\bekleri(yle|ile)\b"))
_CONTAINERS = (FileType.ZIP,)  # e-postalar (EML/MSG) artık kendileri de belge; yalnızca arşivler kapsayıcıdır


def _fmt_date(d: date) -> str:
    return d.strftime("%d.%m.%Y")


@dataclass
class _Annex:
    obj: PetitionAnnex
    index: int
    number: int
    types: set[str]
    plural: bool
    token_rx: list[tuple[str, re.Pattern]]
    amounts: list[tuple[Decimal, str]]
    entities: list[tuple[str, re.Pattern]] = field(default_factory=list)  # "ve ekleri (X, Y ...)" listesi
    quote_grams: set[str] = field(default_factory=set)
    para_vocab: set[str] = field(default_factory=set)   # atıf cümlelerinin ayırt edici sözcükleri
    title_from_sentence: bool = False  # başlık atıf cümlesinden çıkarıldı (liste/etiket açıklaması yok)
    weak_type: bool = False  # ekin türü klasördeki belgelerin çoğunda var (her şey fatura): tür ayırt edici değil
    type_shared: int = 1     # dilekçede bu ekle aynı türü paylaşan ek sayısı (kendisi dahil)
    case_nos: set[str] = field(default_factory=set)     # başlık + atıf cümlelerindeki esas/karar numaraları
    times: set[str] = field(default_factory=set)        # atıf cümlelerindeki saatler (18:10)
    type_count: dict[str, int] = field(default_factory=dict)   # tür -> dilekçede o türü taşıyan ek sayısı
    para_info: list[tuple[str, frozenset, float]] = field(default_factory=list)  # (sözcük, anahtarlar, ayırt edicilik)
    cents: set[int] = field(default_factory=set)        # ek tutarları (kuruş cinsinden; para birimsiz karşılaştırma)
    common_dates: set[date] = field(default_factory=set)   # dilekçede 3+ ekin bağlamında geçen tarihler
    mixed: bool = False      # ek farklı türden belgeleri sayıyor ("yazısı ile … ekinde yer alan … Beyannamesi ile …")


@dataclass
class _Cand:
    doc: ClientDocument
    seg: DocumentSegment
    text: str
    dates: set[date]
    amounts: list[tuple[Decimal, str]]
    types: set[str]
    folded: str = ""
    head: str = ""                                   # belgenin başı (başlık + ilk sayfa civarı)
    head_dates: set[date] = field(default_factory=set)
    grams: set[str] = field(default_factory=set)     # 3'lü sözcük dizileri (alıntı karşılaştırması)
    scope: str = ""     # sözcük kanıtının arandığı kısım: ilk SCOPE_PAGES sayfa (161 sayfalık derlemede gövdede
                        # her sözcük bir yerde geçer; tesadüfi eşleşme olmasın)
    scope_keys: set[str] = field(default_factory=set)   # kapsamdaki sözcüklerin OCR'a dayanıklı anahtarları
    full_keys: set[str] = field(default_factory=set)    # parçanın tüm metnindeki sözcük anahtarları
    numkeys: set[int] = field(default_factory=set)      # metindeki tüm sayılar (kuruş cinsinden)
    file_annex: Optional[int] = None                    # dosya adındaki "Ek-N" etiketi (bkz. _file_annex_no)
    petition_like: bool = False                         # dilekçe biçimli (hitap + vekil imzası), bkz. dilekce_bicimli


SCOPE_PAGES = 3
LEFTOVER_RIVAL_HARD = 5.0   # artık parçanın başka eke ait somut kanıtı bu ağırlığı aşarsa bağımsız belge sayılır
_LEFTOVER_HARD_FIELDS = {"tarih", "tutar", "tutar_toplamı", "esas_karar_no", "saat", "alıntı_benzerliği", "yazar",
                         "dosya_adı_ek_no"}
COMMON_DATE_ANNEXES = 3
_WEAK_FIELDS = {"anlamsal_benzerlik", "yaygın_tür", "anlamsal_en_yakın"}  # "somut kanıt" sayılmayanlar
_RULE_SOLID = {"tutar", "tutar (para birimsiz)", "tutar_toplamı", "tarih", "esas_karar_no", "saat",
               "alıntı_benzerliği", "yazar", "dosya_adı_ek_no"}   # yapay zekâ hakemliğinin tek başına reddedemeyeceği kural kanıtları
_RULE_SOLID_BASE = {x.split(" ")[0] for x in _RULE_SOLID}


@dataclass
class _Score:
    value: float = 0.0
    evidence: list[MatchEvidence] = field(default_factory=list)
    rationale: str = ""
    multi_ok: bool = False
    conflict: bool = False
    quote: Optional[float] = None   # alıntı sözcüklerinin belgede bulunma oranı (0..1)
    vetoed: bool = False            # yapay zekâ hakemliği "bu eke ait değil" dedi
    scattered: bool = False         # dağılmış derleme dosyası tek eke toplandı (güven sınırlı)


def _plural_cue(annex: PetitionAnnex, types: set[str]) -> bool:
    f = fold_text(f"{annex.title} {annex.evidence_subject}")
    for t in types:
        for kw in DOC_TYPES[t]:
            if re.search(r"(?<![a-z])" + re.escape(kw) + r"(lar|ler|lari|leri|s)(?![a-z])", f):
                return True
    return any(rx.search(f) for rx in _PLURAL_CUES)


CONT_MIN_SIM = 0.12   # devam dosyası için en düşük kelime benzerliği (Jaccard)
CONT_MARGIN = 0.04    # en iyi aday ile ikinci arasındaki en düşük fark
_MID_SECTION_RX = re.compile(r"^\s*(?:[B-HJ-Z]|[2-9]|[1-9]\d|II|III|IV|V|VI|VII|VIII|IX|X)\s*[.)]\s+\S")


def _max_assignment(weight: list[list[float]]) -> list[tuple[int, int]]:
    """Toplam ağırlığı en büyük bire bir eşleme (Macar algoritması, O(n³)). Ağırlığı 0 olan çiftler dönmez."""
    rows = len(weight)
    cols = len(weight[0]) if rows else 0
    if not rows or not cols:
        return []
    n = max(rows, cols)
    big = max((w for r in weight for w in r), default=0.0)
    cost = [[big - (weight[i][j] if i < rows and j < cols else 0.0) for j in range(n)] for i in range(n)]
    inf = float("inf")
    u, v, p, way = [0.0] * (n + 1), [0.0] * (n + 1), [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out = []
    for j in range(1, n + 1):
        i = p[j] - 1
        if i < rows and j - 1 < cols and weight[i][j - 1] > 0:
            out.append((i, j - 1))
    return out


_PAGE_CITE_RX = re.compile(r"(?<![\wçğıöşü])(?:s|sf|syf|sayfa|sh)\.?\s*\d", re.IGNORECASE)


def _cites_page(annex: PetitionAnnex) -> bool:
    """Atıf bir sayfa numarası veriyor mu? ('… Bilirkişi Raporu, s. 8')"""
    return any(_PAGE_CITE_RX.search(r.context or "") for r in annex.references)


SECOND_DOC_MAX_CONF = 74.0   # yalnız benzerlikle gelen ikinci belgenin üst güveni (src.ui.style: <75 = "Kontrol edin")
SIMILARITY_ONLY_MAX_CONF = 84.0   # tarih/tutar tutmayan, yalnız benzerlikle gelen eşleşmenin üst güveni ("Muhtemel")
_TIRE_CEVIRI = str.maketrans({"­": "-", "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-"})
_TEXT_ANNEX_RX = re.compile(r"(?<![a-z0-9])ek\s*[-.:]?\s*(\d{1,3})(?!\d)")


def _text_annex_nos(c: _Cand) -> set[int]:
    """Belgenin başında (ilk sayfalar) açıkça yazılı ek numaraları ("EK-3", "Ek 3")."""
    metin = (c.head or c.folded[:HEAD_CHARS]).translate(_TIRE_CEVIRI)    # KUSUR-64: PDF tire glifleri
    return {int(n) for n in _TEXT_ANNEX_RX.findall(metin)}


def _second_doc_named(a: _Annex, c: _Cand, others: list[_Cand]) -> bool:
    """İkinci/sonraki belge o ek numarasıyla açıkça anılıyor mu (dosya adı, belge içeriği, aynı dosyanın parçası)?"""
    n = a.obj.annex_number
    if c.file_annex is not None and c.file_annex == n:
        return True
    if n in _text_annex_nos(c):
        return True
    return any(o.doc.id == c.doc.id for o in others)   # bileşik PDF'in aynı ek için ayrılmış parçası


def _first_page(c: _Cand):
    from src.ai_local.document_splitter import _Page

    i = c.seg.page_start
    return _Page(c.doc.pages[i].text if i < len(c.doc.pages) else "")


def _is_cover(c: _Cand) -> bool:
    """Segmentin ilk sayfası bir belge başlığıyla (rapor kapağı vb.) mı açılıyor?"""
    return bool(_first_page(c).title_type)


def _cover_fits(a: _Annex, c: _Cand) -> bool:
    """Kapak bu eke uyar mı: tür ve (varsa) tarih çelişmemeli."""
    t = _first_page(c).title_type
    if not a.types or not t or t not in a.types:
        return False  # kapak yalnızca türü bilinen ve uyan eke verilir (ör. 'Rapor' kapağı -> '… Rapor' eki)
    if a.obj.expected_dates and c.head_dates and not (set(a.obj.expected_dates) & c.head_dates):
        return False
    return True


def _starts_mid_document(c: _Cand) -> bool:
    """Dosyanın ilk sayfası başlıksız ve bir bölümün ortasından mı açılıyor?"""
    from src.ai_local.document_splitter import _Page

    first = c.doc.pages[c.seg.page_start].text if c.seg.page_start < len(c.doc.pages) else ""
    p = _Page(first)
    if not p.lines or p.title_type or p.caps_title and not _MID_SECTION_RX.match(p.lines[0]):
        return False
    return bool(p.starts_mid_sentence or _MID_SECTION_RX.match(p.lines[0]) or
                (p.pagenum and p.pagenum[0] > 1) or (p.footer_num and p.footer_num > 1))


COMPILATION_MIN_PAGES = 20
COMPILATION_MAX_UNTYPED = 0.3
COMPILATION_DOMINANT = 0.8   # baskın türün sayfa payı (yanındaki irsaliye/makbuz/dekont sayfaları derlemeyi bozmaz)
_COMPILATION_COMPANIONS = {"Fatura": {"İrsaliye", "Makbuz", "Dekont", "Teklif"}}


def _merge_compilation(doc: ClientDocument) -> None:
    """Tek türlü derleme dosyası (tek başlık altında toplanmış çok sayfalı faturalar) bölme sonucunda parçalara
    ayrılmışsa eşleştirmede TEK belge sayılır; aksi hâlde her fatura grubu başka bir "fatura" ekine dağılıyordu.
    Bir tür sayfaların %80'ini kapsamalı (ör. çok sayfa fatura + birkaç irsaliye/makbuz/teklif/dekont). Farklı türden
    parçalar (fesih bildirimi + dekont) ya da çoğu türsüz parçalar (fatura + poliçe) bölünmüş kalır."""
    segs = doc.segments
    if len(segs) < 2 or doc.page_count < COMPILATION_MIN_PAGES:
        return
    pages_by_type: dict[str, int] = {}
    for s in segs:
        if s.doc_type:
            pages_by_type[s.doc_type] = pages_by_type.get(s.doc_type, 0) + s.page_count
    untyped = sum(s.page_count for s in segs if not s.doc_type)
    if not pages_by_type or untyped > COMPILATION_MAX_UNTYPED * doc.page_count:
        return
    main_type, main_pages = max(pages_by_type.items(), key=lambda t: t[1])
    if main_pages < COMPILATION_DOMINANT * doc.page_count:
        return
    # Yalnız faturanın yanında doğal olarak bulunan türler derlemeyi bozmaz; poliçe + fatura
    # gibi farklı belgeler ayrı kalır.
    if set(pages_by_type) - {main_type} - _COMPILATION_COMPANIONS.get(main_type, set()):
        return
    first = segs[0]
    merged = DocumentSegment(
        document_id=doc.id, source_file=doc.original_name, page_start=first.page_start,
        page_end=segs[-1].page_end, doc_type=main_type, title=first.title, summary=first.summary,
        language=first.language, detected_dates=sorted({x for s in segs for x in s.detected_dates}),
        detected_amounts=list(dict.fromkeys(x for s in segs for x in s.detected_amounts)),
        split_confidence=min(s.split_confidence for s in segs),
        is_virtual=not (first.page_start == 0 and segs[-1].page_end >= doc.page_count - 1))
    log.info("Eşleştirme: %s (%d sayfa, %d parça, tür %s) tek derleme belgesi sayıldı",
             doc.original_name, doc.page_count, len(segs), merged.doc_type)
    doc.segments = [merged]


def _later_part(doc: ClientDocument, seg: DocumentSegment) -> bool:
    from src.ai_local.document_splitter import _Page

    if seg.page_start >= len(doc.pages):
        return False
    p = _Page(doc.pages[seg.page_start].text)
    if p.title_type:
        return False
    # Resmî yazının ilk sayfası: "Sayı : …" ve "Konu : …" künye satırları (sayfa sonundaki tek başına bir rakam
    # sayfa numarası sanılıp başlık ve tarih "belge ortası" sayılmasın)
    head = [fold_text(x) for x in p.lines[:10]]
    if any(re.match(r"\W*sayi\b", x) for x in head) and any(re.match(r"\W*konu\b", x) for x in head):
        return False
    # "D. TALEP EDİLEN BEDELLER …" gibi ilk bölüm olmayan bir başlıkla ya da sayfa no > 1 ile açılıyor
    return bool((p.pagenum and p.pagenum[0] > 1) or (p.footer_num and p.footer_num > 1)
                or (p.lines and _MID_SECTION_RX.match(p.lines[0])))


def _vocab(c: _Cand) -> set[str]:
    return {w for w in re.findall(r"[a-z]{5,}", c.folded) if w not in _STOP_TOKENS}


def _vocab_sim(a: _Cand, b: _Cand) -> float:
    va, vb = _vocab(a), _vocab(b)
    return len(va & vb) / len(va | vb) if va and vb else 0.0


_ATTACH_RX = re.compile(r"\b(ekleri|belgeleri|ekleriyle)\b")
_ENTITY_GENERIC = {"belgeleri", "belgesi", "ekleri", "faturalari", "faturasi", "makbuzlari", "vb", "vs", "diger"}


def _entities(annex: PetitionAnnex) -> list[tuple[str, re.Pattern]]:
    """'Nihai Fatura ve ekleri (Delta Marine, Kuzey Vinç, Ege Tercüme belgeleri)' -> kurum adları.

    Yalnızca başlık eklerin de dahil olduğunu söylüyorsa; her ad tam öbek olarak aranır."""
    f = fold_text(annex.title)
    if not _ATTACH_RX.search(f):
        return []
    out = []
    for grp in re.findall(r"\(([^)]*,[^)]*)\)", annex.title):
        for part in re.split(r",|\bve\b", grp):
            words = [w for w in re.findall(r"[a-z0-9]+", fold_text(part)) if w not in _ENTITY_GENERIC]
            if not words or sum(len(w) for w in words) < 5:
                continue
            out.append((" ".join(words), kw_regex(" ".join(words))))
    return out


def _title_tokens(annex: PetitionAnnex) -> list[tuple[str, re.Pattern]]:
    out = []
    for w in re.findall(r"[a-z]{4,}", fold_text(annex.title)):
        if w in _STOP_TOKENS or any(w.startswith(kw[:5]) for kws in DOC_TYPES.values() for kw in kws):
            continue
        stem = w[:6]
        out.append((w, kw_regex(stem)))
    return out


def _seg_types(seg: DocumentSegment) -> set[str]:
    ts = {t for _, t in types_in(f"{seg.doc_type} {seg.title}")}
    if seg.doc_type in DOC_TYPES:
        ts.add(seg.doc_type)
    return ts


def _seg_text(doc: ClientDocument, seg: DocumentSegment) -> str:
    return "\n".join(p.text for p in doc.pages if seg.page_start <= p.page_index <= seg.page_end)


def _parse_amounts(items: list[str]) -> list[tuple[Decimal, str]]:
    out = []
    for s in items:
        v = parse_amount_value(s)
        if v:
            out.append(v)
    return out


# Atıf cümlesindeki sözcüklerin taranmış (OCR'lı) belgede aranması: ilk 5 harf anahtar olarak kullanılır (ekler,
# OCR bozulmaları sondaki harflerde olur) ve birkaç alan eş anlamlısı aynı anahtar kümesine konur.
_SYN_GROUPS = [
    {"ekspe", "sorve", "surve", "gozet", "exper"},       # ekspertiz ~ sörvey / gözetim
    {"avuka", "law", "hukuk", "attor", "lawye"},         # avukatlık ~ law firm
    {"muste", "custo", "clien"},                         # müşteri
    {"liman", "port", "harbo"},                          # liman
    {"tekli", "offer", "quota", "propo"},                # teklif
    {"serti", "certi"},                                  # sertifika
    {"sozle", "contr", "agree"},                         # sözleşme
    {"fatur", "invoi"},                                  # fatura
    {"odeme", "payme"},                                  # ödeme
    {"kiral", "lease", "rent"},                          # kira(lama)
    {"sigor", "insur"},                                  # sigorta
    {"hasar", "damag"},                                  # hasar
]
_SYN_OF: dict[str, frozenset] = {k: frozenset(g) for g in _SYN_GROUPS for k in g}


def _word_key(w: str) -> str:
    return w[:5] if len(w) >= 5 else w


def _keys_of(w: str) -> frozenset:
    k = _word_key(w)
    return _SYN_OF.get(k, frozenset({k}))


def _scope_keys(folded: str) -> set[str]:
    return {_word_key(w) for w in re.findall(r"[a-z]{3,}", folded)}


_NUM_TOKEN_RX = re.compile(r"\d[\d.,]*\d")


def _num_cents(tok: str) -> Optional[int]:
    """'5.764,00' / '5,764,00' (OCR) / '5.764' -> kuruş cinsinden tam sayı (para birimi aranmaz)."""
    ds = re.sub(r"\D", "", tok)
    if not ds or len(ds) > 13:
        return None
    return int(ds) if re.search(r"[.,]\d{2}$", tok) else int(ds) * 100


def _numkeys(text: str) -> set[int]:
    return {c for c in (_num_cents(t) for t in _NUM_TOKEN_RX.findall(text)) if c}


LOOSE_AMOUNT_MIN = Decimal(1000)
LOOSE_AMOUNT_FACTOR = 0.8


def _build_para_info(annexes: list[_Annex], cands: list[_Cand]) -> None:
    """Atıf cümlesi sözcüklerinin ayırt ediciliği: az sayıda adayda geçen sözcük ("ekspertiz", "müşteri") güçlü,
    çoğunda geçen ("sunuyoruz", "dilekçeye") değersizdir. Ağırlık = idf (0..1)."""
    import math

    n = len(cands)
    # Birçok ekin atıf cümlesinde ortak geçen sözcükler ("ücreti", "dolari", "masrafa", "sunuyoruz") hangi ek
    # olduğunu söylemez: ağırlık, sözcüğü taşıyan ek sayısına bölünür.
    shared: dict[str, int] = {}
    for a in annexes:
        for k in {_word_key(w) for w in a.para_vocab}:
            shared[k] = shared.get(k, 0) + 1
    for a in annexes:
        info = []
        for w in a.para_vocab:
            keys = _keys_of(w)
            df = sum(1 for c in cands if keys & c.scope_keys)
            if df == 0 or (n >= 4 and df / n > 0.6):
                continue
            # tüm metinde yaygın sözcük (her faturada "yalnız", "düzenlenen") küçük bir parçada tesadüfen az görünse
            # de ayırt edici değildir
            if n >= FULL_DF_MIN_CANDS and sum(1 for c in cands if keys & c.full_keys) / n > FULL_DF_MAX:
                continue
            idf = math.log((n + 1) / (df + 0.5)) / math.log(n + 1)
            info.append((w, keys, idf / shared.get(_word_key(w), 1)))
        a.para_info = info


_ILGI_RX = re.compile(r"\W*(?:ilgi|ref|referans)\b")


def _build_cands(docs: list[ClientDocument]) -> list[_Cand]:
    cands = []
    for doc in docs:
        if doc.file_type in _CONTAINERS or doc.page_count <= 0:
            continue
        for seg in doc.segments:
            text = _seg_text(doc, seg)
            dates = set(seg.detected_dates) or set(extract_dates(text))
            amounts = _parse_amounts(seg.detected_amounts or extract_amounts(text))
            c = _Cand(doc, seg, text, dates, amounts, _seg_types(seg), fold_text(f"{seg.title}\n{text}"))
            c.head = fold_text(f"{seg.title}\n{text[:HEAD_CHARS]}")
            # "İlgi: 11/04/2017 tarihli dilekçeniz" satırı cevap yazısının değil, cevap verilen belgenin tarihidir
            c.head_dates = set(extract_dates("\n".join(ln for ln in text[:HEAD_CHARS].splitlines()
                                                       if not _ILGI_RX.match(fold_text(ln)))))
            if _later_part(doc, seg):
                # Sayfa no > 1 ile başlayan parça (ikiye bölünmüş dilekçenin 2. yarısı): ilk satırları belgenin
                # başı değil, ortasıdır; buradaki tarih/sözcükler "belge başı" kanıtı sayılmaz.
                c.head, c.head_dates = " ", set()
            c.grams = _grams(text)
            first = "\n".join(p.text for p in doc.pages
                              if seg.page_start <= p.page_index < seg.page_start + SCOPE_PAGES)
            c.scope = fold_text(f"{seg.title}\n{first}")
            c.scope_keys = _scope_keys(c.scope)
            c.full_keys = c.scope_keys | _scope_keys(c.folded)
            c.numkeys = _numkeys(text)
            # Yalnız klasörde doğrudan duran dosyaların adı avukatın etiketidir; e-posta/arşiv içinden çıkan ekler
            # ("ek_01.pdf" gibi, her e-postada yeniden başlar) genel addır, etiket sayılmaz.
            c.file_annex = _file_annex_no(doc.original_name) if doc.parent_id is None else None
            c.petition_like = dilekce_bicimli(text)
            cands.append(c)
    return cands


# --------------------------------------------------------------------------- #
# Dilekçe biçimli belgeler : klasördeki başka bir dilekçe/talep (icra müdürlüğüne hitaplı,
# vekil imzalı) yalnız sözcük/tür benzerliğiyle bir eke girmez; ancak ek dilekçeyi anıyorsa ya da dosya adı o
# ekin numarasını taşıyorsa eşleşebilir. Aksi hâlde Açıkta Kalan Belgeler'e düşer.
# --------------------------------------------------------------------------- #

_EK_DILEKCE_RX = re.compile(r"dilekce|basvuru|(?<![a-z])(?:talebimiz|itirazimiz|sikayetimiz|beyanimiz|cevabimiz"
                            r"|talep yazi|savunmamiz)")
# Ek belirli bir dilekçe türünü anıyorsa ("Cevap dilekçesi") aday dilekçenin ilk satırları da o türü anmalı
_DILEKCE_TURLERI = ("cevap", "talep", "itiraz", "sikayet", "beyan", "istinaf", "temyiz", "savunma", "replik",
                    "duplik", "tavzih", "islah")
REF_WINDOW = 60   # atıf cümlesinde ek işaretinin çevresinde bakılan karakter


def _ek_metinleri(annex: PetitionAnnex) -> list[str]:
    parts = [fold_text(f"{annex.title} {annex.evidence_subject}")]
    for r in annex.references:
        ctx = fold_text(r.context or "")
        raw = fold_text(r.raw_text or "")
        pos = ctx.find(raw) if raw else -1
        parts.append(ctx[max(0, pos - REF_WINDOW):pos + len(raw) + REF_WINDOW] if pos >= 0 else ctx)
    return parts


def ek_dilekce_anar(annex: PetitionAnnex) -> bool:
    """Ek başlığı ya da atıf cümlesi (ek işaretinin yakını) bir dilekçe/talep/başvuru/beyan/cevap anıyor mu."""
    return any(_EK_DILEKCE_RX.search(p) for p in _ek_metinleri(annex))


def _dilekce_turu_uyar(annex: PetitionAnnex, c: "_Cand") -> bool:
    """Ek belirli dilekçe türleri anıyorsa, adayın ilk satırlarında (hitap hariç) bunlardan biri geçmeli."""
    ek = " ".join(_ek_metinleri(annex))
    turler = [t for t in _DILEKCE_TURLERI if re.search(r"(?<![a-z])" + t[:-1], ek)]
    if not turler:
        return True
    # Dilekçenin türü başlık satırında ("İSTİNAFA CEVAP DİLEKÇESİ") ya da KONU satırında yazar; gövde cümleleri
    # ("müzekkere cevaplarının …") sayılmaz. Antetli dilekçede başlık 20-30. satıra kadar inebilir.
    satirlar = [ln.strip() for ln in c.text.splitlines()[:40] if ln.strip()]
    secili = [ln for ln in satirlar
              if fold_text(ln).startswith("konu") or _PETITION_TITLE_RX.search(fold_text(ln))
              or (len(ln) <= 70 and sum(ch.isupper() for ch in ln) > 0.6 * max(1, sum(ch.isalpha() for ch in ln)))]
    bas = fold_text("\n".join(secili) + "\n" + c.seg.title)
    return any(re.search(r"(?<![a-z])" + t[:-1], bas) for t in turler)


def _dilekce_engeli(a: "_Annex", c: "_Cand") -> bool:
    """Dilekçe biçimli aday bu eke giremez mi (istisnalar: dosya adı bu ekin numarası; ek dilekçeyi anıyor)."""
    if not c.petition_like:
        return False
    if c.file_annex is not None:
        return c.file_annex != a.number
    return not (ek_dilekce_anar(a.obj) and _dilekce_turu_uyar(a.obj, c))


def _build_annexes(analysis: PetitionAnalysis, numbering: Optional[dict[str, int]]) -> list[_Annex]:
    out = []
    for i, a in enumerate(analysis.annexes):
        types = {t for _, t in types_in(a.title)} or {t for _, t in types_in(a.evidence_subject)}
        if not {t for _, t in types_in(a.title)}:
            types = set()  # başlıkta tür yoksa konu cümlesinden tür çıkarma (gürültülü)
        out.append(_Annex(
            obj=a, index=i, number=(numbering or {}).get(a.id, a.annex_number), types=types,
            plural=_plural_cue(a, types) or _multi_citation(a), token_rx=_title_tokens(a),
            amounts=_parse_amounts(a.expected_amounts),
            entities=_entities(a), quote_grams=_grams(a.quoted_text), para_vocab=_para_vocab(a),
            case_nos=_annex_case_numbers(a), times=_times(_annex_text(a))))
        out[-1].title_from_sentence = _title_from_sentence(a)
        out[-1].mixed = any(rx.search(fold_text(f"{a.title} {a.evidence_subject}")) for rx in _MIXED_CUES)
        out[-1].cents = {int((v * 100).to_integral_value()) for v, _ in out[-1].amounts if v >= LOOSE_AMOUNT_MIN}
        if len(_annex_case_pairs(a)) >= 2:
            out[-1].plural = True  # "… 2018/1234 E. kararı, birebir aynı yönde 2019/45678 E. kararı": iki belge
    return out


COMMON_DF = 0.3       # adayların bu oranından fazlasında geçen başlık sözcüğü ayırt edici değildir
COMMON_MIN_DOCS = 5
COMMON_TYPE_DF = 2.0  # kapalı: ölçümde zararlı; tür yaygınlığı ayırt edici değil


def _drop_common_tokens(annexes: list[_Annex], cands: list[_Cand]) -> None:
    """Klasördeki belgelerin çoğunda geçen başlık sözcüklerini (müvekkilin şirket adı "Örnek Deniz İşletmeciliği",
    şehir "Kocaeli", liman adı) eşleştirme kanıtından çıkarır. Tüm sözcükler yaygınsa liste olduğu gibi kalır."""
    files = {}
    ftypes: dict[str, set[str]] = {}
    for c in cands:
        files.setdefault(c.doc.id, []).append(c.folded)
        ftypes.setdefault(c.doc.id, set()).update(c.types)
    texts = ["\n".join(v) for v in files.values()]
    if len(texts) < COMMON_MIN_DOCS * 2:
        return
    for a in annexes:
        if a.types:
            tdf = sum(1 for ts in ftypes.values() if ts & a.types)
            a.weak_type = tdf >= COMMON_MIN_DOCS and tdf / len(texts) > COMMON_TYPE_DF
        keep, common = [], []
        for w, rx in a.token_rx:
            df = sum(1 for t in texts if rx.search(t))
            (common if df >= COMMON_MIN_DOCS and df / len(texts) > COMMON_DF else keep).append((w, rx))
        if common and keep:
            log.info("EK-%s: yaygın başlık sözcükleri kanıt sayılmıyor: %s", a.number, gizli(", ".join(w for w, _ in common)))
            a.token_rx = keep


def _inner_sum(targets: list[tuple[Decimal, str]], amounts: list[tuple[Decimal, str]]) -> str:
    """Belgedeki 2–4 farklı tutarın toplamı atıftaki bir tutara eşitse açıklamasını döndürür."""
    for target, cur in targets:
        pool = sorted({v for v, k in amounts if k == cur and v < target})[:12]
        for size in range(2, min(4, len(pool)) + 1):
            for combo in itertools.combinations(pool, size):
                if abs(sum(combo) - target) < Decimal("0.01"):
                    return " + ".join(format_amount(v, cur) for v in combo) + f" = {format_amount(target, cur)}"
    return ""


def _sum_matches(annexes: list[_Annex], cands: list[_Cand]) -> dict[tuple[int, int], str]:
    """(annex.index, cand index) -> 'a + b = toplam' açıklaması; yalnızca tek başına tutar eşleşmeyenler."""
    res: dict[tuple[int, int], str] = {}
    for a in annexes:
        for target, cur in a.amounts:
            pool = []
            for ci, c in enumerate(cands):
                if a.types and not (a.types & c.types):
                    continue
                if (target, cur) in c.amounts:
                    continue
                tot = max((v for v, k in c.amounts if k == cur), default=None)
                if tot is not None and tot < target:
                    pool.append((ci, tot))
            pool = pool[:14]
            found = None
            for size in range(2, min(4, len(pool)) + 1):
                for combo in itertools.combinations(pool, size):
                    if abs(sum(t for _, t in combo) - target) < Decimal("0.01"):
                        found = combo
                        break
                if found:
                    break
            if found:
                desc = " + ".join(format_amount(t, cur) for _, t in found) + f" = {format_amount(target, cur)}"
                for ci, _ in found:
                    res.setdefault((a.index, ci), desc)
    return res


def _para_applies(a: _Annex, c: _Cand) -> bool:
    # Başka bir dilekçe (ör. aynı davadaki istinaf cevabı) olayın tamamını anlatır; atıf cümlesinin sözcüklerini
    # doğal olarak içerir. Bu yüzden ek bir dilekçe değilse dilekçelere paragraf kanıtı verilmez.
    petition_like = "Dilekçe" in c.types and "Dilekçe" not in a.types
    return (not a.quote_grams and (not a.token_rx or a.title_from_sentence) and len(a.para_vocab) >= 4
            and not petition_like)


def _para_ratio(a: _Annex, c: _Cand) -> tuple[float, list[tuple[str, float]], set[str]]:
    """(ham oran 0..1, ayırt edici eşleşmeler [(sözcük, ağırlık)], eşleşen sözcükler)."""
    cv = set(re.findall(r"[a-z]{3,}", c.scope or c.folded))
    hit = a.para_vocab & cv
    ratio = len(hit) / min(len(a.para_vocab), 12)
    idf_hits = [(w, wt) for w, keys, wt in a.para_info if keys & c.scope_keys]
    if idf_hits:
        ratio = max(ratio, sum(wt for _, wt in idf_hits) / PARA_IDF_FULL)   # sınırsız: eşitlik tespitinde kullanılır
        hit = hit | {w for w, _ in idf_hits}
    return max(0.0, ratio), idf_hits, hit


def _para_scales(annexes: list[_Annex], cands: list[_Cand]) -> dict[tuple[int, int], float]:
    """Bir aday belgede birçok ekin atıf sözcükleri aynı anda güçlü eşleşiyorsa (uzun e-posta yazışması, geniş şartname:
    her cümleden birkaç sözcük bir yerde geçer) bu ayırt edici değil gürültüdür: puan, güçlü rakip sayısının
    kareköküne bölünür."""
    unc: dict[tuple[int, int], float] = {}
    for ci, c in enumerate(cands):
        for a in annexes:
            if _para_applies(a, c):
                unc[(a.index, ci)] = _para_ratio(a, c)[0]
    raw = {k: min(1.0, v) for k, v in unc.items()}   # sınırlı oran: "güçlü" = doygun
    ai_by_index = {a.index: a for a in annexes}
    frac: dict[tuple[int, int], float] = {}
    for (ai, ci), _ in unc.items():
        a = ai_by_index[ai]
        total = sum(wt for _, _, wt in a.para_info) or 1.0
        frac[(ai, ci)] = sum(wt for _, keys, wt in a.para_info if keys & cands[ci].scope_keys) / total
    out: dict[tuple[int, int], float] = {}
    # belge ekseninde: aynı belgede birden çok ek güçlü eşleşiyor; en çok sözcük tutturan ek (sınırsız oranda
    # birinci) puanını korur, diğerleri gürültü sayılıp bölünür
    for ci in range(len(cands)):
        st = {ai: v for (ai, cj), v in raw.items() if cj == ci}
        ties = sum(1 for v in st.values() if v >= PARA_TIE_RATIO)
        if ties > 1:
            # birinci ek: atıf cümlesinin sözcük ağırlığının en büyük payını bu belgede bulan (uzun cümle lehine değil)
            first = max(st, key=lambda ai: (frac[(ai, ci)], unc[(ai, ci)]))
            for ai in st:
                if ai != first:
                    out[(ai, ci)] = 1.0 / (ties ** 0.5)
    # ek ekseninde: aynı ek çok sayıda belgede güçlü eşleşiyor (ör. genel bir "ödeme" cümlesi birçok e-postada geçer);
    # en çok iki belge (ör. irsaliye + fatura) olağan, fazlası gürültü
    for a in annexes:
        sa = {ci: v for (ai, ci), v in raw.items() if ai == a.index}
        # farklı DOSYALAR sayılır: tek bir dosyanın bölünmüş parçalarının hepsinde eşleşmesi doğaldır
        k = len({cands[ci].doc.id for ci, v in sa.items() if v >= PARA_TIE_RATIO})
        if k > 2:
            for ci in sa:
                out[(a.index, ci)] = out.get((a.index, ci), 1.0) * (2.0 / k)
    return out


def _dosya_sozcukleri(doc: ClientDocument) -> set[str]:
    """Dosya adındaki (uzantısız) 4+ harfli sözcükler."""
    return set(re.findall(r"[a-z]{4,}", fold_text(re.sub(r"\.[A-Za-z0-9]{2,5}$", "", doc.original_name))))


def _score_pair(a: _Annex, c: _Cand, sum_desc: Optional[str], emb_cos: Optional[float],
                emb_rank: Optional[bool] = None, para_scale: float = 1.0) -> _Score:
    ev: list[MatchEvidence] = []
    earned = applicable = 0.0
    s = _Score()
    d_txt = amt_txt = tok_txt = typ_txt = ""

    # tarih — dilekçede 3+ ekin bağlamında geçen tarih hangi ek olduğunu
    # söylemez: tutarsa kanıttır, tutmazsa aleyhte sayılmaz.
    head = sorted(set(a.obj.expected_dates) & c.head_dates)
    common = head or sorted(set(a.obj.expected_dates) & c.dates)
    if a.obj.expected_dates and (common or set(a.obj.expected_dates) - a.common_dates):
        applicable += W_DATE
        if common:
            w = W_DATE if head else W_DATE * BODY_ONLY_FACTOR
            if set(common) <= a.common_dates:
                w = W_DATE * BODY_ONLY_FACTOR   # ortak bağlam tarihi: tutması kimlik değil
            earned += w
            d_txt = ", ".join(_fmt_date(d) for d in common)
            ev.append(MatchEvidence(field="tarih" if head else "tarih (metin içinde)", value=d_txt,
                                    weight=round(w, 2)))
        else:
            # İmza günü ile sunuş/gönderim günü çoğu zaman 1-2 gün farklıdır ("26.08 tarihli dilekçemiz" ↔ belgede
            # 25.08): çelişki değil, kısmi uyum.
            near = sorted((abs((e - d).days), d) for e in a.obj.expected_dates for d in c.head_dates
                          if 0 < abs((e - d).days) <= DATE_NEAR_DAYS)
            if near:
                w = W_DATE * DATE_NEAR_FACTOR
                earned += w
                gap, d = near[0]
                d_txt = f"{_fmt_date(d)} ({gap} gün farkla)"
                ev.append(MatchEvidence(field="tarih (yakın)", value=d_txt, weight=round(w, 2)))
    # tutar
    exact = [(v, k) for v, k in a.amounts if (v, k) in c.amounts]
    amount_earned_before = earned
    if a.amounts:
        applicable += W_AMOUNT
        if exact:
            earned += W_AMOUNT
            amt_txt = ", ".join(format_amount(v, k) for v, k in exact)
            ev.append(MatchEvidence(field="tutar", value=amt_txt, weight=W_AMOUNT))
        elif sum_desc:
            w = W_AMOUNT * SUM_MATCH_FACTOR
            earned += w
            s.multi_ok = True
            ev.append(MatchEvidence(field="tutar_toplamı", value=sum_desc, weight=round(w, 2)))
        elif (inner := _inner_sum(a.amounts, c.amounts)):
            # Aynı parçadaki birden çok faturanın toplamı atıftaki tutara eşit (örn. 2.264 + 3.500 = 5.764 USD)
            earned += W_AMOUNT * SUM_MATCH_FACTOR
            amt_txt = inner
            ev.append(MatchEvidence(field="tutar_toplamı", value=inner, weight=round(W_AMOUNT * SUM_MATCH_FACTOR, 2)))
        elif a.cents & c.numkeys:
            # Dilekçe tutarı başka para biriminde verilmiş olabilir (USD karşılığı; fatura TL) ya da belgede para
            # birimi OCR'da okunmamıştır: büyük bir tutarın aynı rakamlarla belgede geçmesi güçlü ipucudur.
            w = W_AMOUNT * LOOSE_AMOUNT_FACTOR
            earned += w
            amt_txt = ", ".join(format_amount(v, k) for v, k in a.amounts if int((v * 100).to_integral_value())
                                in c.numkeys)
            ev.append(MatchEvidence(field="tutar (para birimsiz)", value=amt_txt, weight=round(w, 2)))
    if a.amounts and a.mixed and earned == amount_earned_before:
        # Çoğul ekte ("yazısı ile beyannamesi ile alındısı") tutar belgelerden yalnız birinde geçer: tutmaması
        # öbür üyeler için aleyhte kanıt değildir (ör. tutar yalnız üst yazıda geçer, ekindeki belgede geçmez)
        applicable -= W_AMOUNT
    # tür — belgenin türü tanınamadıysa (başlıksız tablo, satış listesi) bu aleyhte kanıt değildir: tam ağırlık
    # yalnız türü bilinen belgelerde "tutmadı" sayılır
    if a.types:
        applicable += W_TYPE if c.types else W_TYPE * UNTYPED_TYPE_WEIGHT
        if a.types & c.types:
            typ_txt = ", ".join(sorted(a.types & c.types))
            if a.weak_type:  # klasördeki belgelerin çoğu bu türde: tür eşleşmesi zayıf kanıt
                earned += W_TYPE * 0.5
                ev.append(MatchEvidence(field="yaygın_tür", value=typ_txt, weight=round(W_TYPE * 0.5, 2)))
            else:
                earned += W_TYPE
                ev.append(MatchEvidence(field="belge_türü", value=typ_txt, weight=W_TYPE))
        elif c.types and any(frozenset({x, y}) in RELATED_TYPES for x in a.types for y in c.types):
            f = 0.75 if any(frozenset({x, y}) in _NEAR_SAME_TYPES for x in a.types for y in c.types) else 0.4
            earned += W_TYPE * f
            typ_txt = "yakın tür"
            ev.append(MatchEvidence(field="belge_türü", value="yakın tür: " + ", ".join(sorted(c.types)),
                                    weight=round(W_TYPE * f, 2)))
        elif c.types and c.file_annex != a.number:
            # Dosya adı bu ekin numarasını taşıyorsa ("EK-2.pdf") yalnız sezgisel tür uyuşmazlığı etiketi ezmez
            # (ör. tapu müdürlüğüne yazılan müzekkere "Tapu" sanılabilir).
            s.conflict = True
    # başlık sözcükleri
    if a.token_rx:
        applicable += W_TOKENS
        head_hit = [w for w, rx in a.token_rx if rx.search(c.head or c.folded)]
        body_hit = [w for w, rx in a.token_rx if w not in head_hit and rx.search(c.scope or c.folded)]
        hit = head_hit + body_hit
        if hit:
            credit = len(head_hit) + BODY_ONLY_FACTOR * len(body_hit)
            w = W_TOKENS * min(1.0, credit / min(3, len(a.token_rx)))
            earned += w
            tok_txt = ", ".join(hit)
            ev.append(MatchEvidence(field="başlık_sözcükleri", value=tok_txt, weight=round(w, 2)))
    # yazar: benzer konulu makaleleri (EK-7 Ertaş / EK-11 Tok) yalnız yazar ayırır
    author = _author_surname(a.obj.title)
    if author:
        applicable += W_AUTHOR
        arx = re.compile(rf"(?<![a-z]){re.escape(author)}(?![a-z])")
        if arx.search(c.head):
            earned += W_AUTHOR
            ev.append(MatchEvidence(field="yazar", value=author, weight=W_AUTHOR))
            tok_txt = (tok_txt + ", " if tok_txt else "") + f"yazar: {author}"
        elif arx.search(c.folded):
            earned += W_AUTHOR * BODY_ONLY_FACTOR
            ev.append(MatchEvidence(field="yazar (metin içinde)", value=author,
                                    weight=round(W_AUTHOR * BODY_ONLY_FACTOR, 2)))
    # saat: "aynı gün 18:10'da … e-posta" <-> e-postanın "Date: 2020-10-20 18:10:03"
    time_txt = ""
    if a.times:
        ctimes = _times(c.head)
        if ctimes:
            applicable += W_TIME
            hit_t = a.times & ctimes
            if hit_t:
                earned += W_TIME
                time_txt = ", ".join(sorted(hit_t))
                ev.append(MatchEvidence(field="saat", value=time_txt, weight=W_TIME))
    # esas / karar numarası: mahkeme kararları ve dosya belgelerinin kimliği
    case_txt = ""
    if a.case_nos:
        cand_nos = _case_numbers(c.head) | _case_numbers(c.text[:HEAD_CHARS])
        # Ekin BAŞLIĞI bir mahkeme/icra dosyasını numarasıyla anıyorsa numarasız belge o dosya değildir: kanıt eksik
        # sayılır (tek bir yer adı benzerliği
        # yetmesin). Numara yalnız atıf cümlesindeyse (ör. cümlede karar anılıyor; "2009/55" gibi
        # tarih parçası da numara sanılabiliyor) yalnız tutarsa kanıttır, tutmazsa aleyhte sayılmaz.
        if _case_numbers(a.obj.title) or a.case_nos & cand_nos:
            applicable += W_CASENO
        if cand_nos:
            hit = a.case_nos & cand_nos
            if hit:
                # e-posta, kesinleşme şerhi, tebliğ mazbatası dosya numarasını yalnız anar (e-posta
                # aynı numarayı anabilir, o ek ise mahkeme dosyasıdır; şerh ve mazbata kararın esas no'sunu taşır)
                # Üst derece kararı gövdesinde alt derece kararının numarasını anar; kendi künyesindeki
                # numaralardan hiçbiri tutmuyorsa eşleşme atıftır, kimlik değil.
                own = _own_case_numbers(c.text[:HEAD_CHARS])
                cited = bool(own) and not (hit & own)
                w = W_CASENO * (0.5 if cited or (c.types & _CASE_REF_TYPES) and not (a.types & c.types) else 1.0)
                earned += w
                case_txt = ", ".join(sorted(hit))
                ev.append(MatchEvidence(field="esas_karar_no", value=case_txt, weight=w))
                # K25: ekin BAŞLIĞI belirli bir dosyayı numarasıyla anıyor ve aday yalnız o numarayı ANAN bir e-posta
                # (kendi dosya künyesi yok, ekin türü e-posta değil): mahkeme/icra dosyası bir e-posta olamaz.
                if _case_numbers(a.obj.title) and c.types == {"E-posta"} and not (a.types & c.types):
                    s.conflict = True
            elif len(cand_nos) >= 2 and _case_numbers(a.obj.title):
                # belgenin kendi dosya numaraları var ve hiçbiri ekin başlığındakiyle örtüşmüyor (atıf cümlesindeki
                # numara çelişki sayılmaz: "2009/55" gibi tarih parçası numara sanılabiliyor)
                s.conflict = True
    # paragraf içeriği: atıfta ne alıntı ne belge adı varsa ("… e-posta bilgilendirmesi yapmış (Bkz. EK-2)"),
    # atfın yapıldığı cümlenin ayırt edici sözcükleri belgede aranır (öncelik: alıntı > belge adı > paragraf)
    para_txt = ""
    if _para_applies(a, c):
        if c.scope or c.folded:
            # ayırt edici (az adayda geçen), OCR'a dayanıklı sözcük eşleşmesi: iki güçlü sözcük tam kanıt
            ratio, idf_hits, hit = _para_ratio(a, c)
            ratio = min(1.0, ratio) * para_scale   # çok sayıda ya da ekle güçlü eşleşme gürültüdür (bkz. _para_scales)
            w = W_PARA * max(0.0, min(1.0, ratio))
            applicable += W_PARA
            earned += w
            if hit:
                para_txt = ", ".join(sorted(hit, key=lambda x: (-dict(idf_hits).get(x, 0), x))[:5])
                ev.append(MatchEvidence(field="atıf_paragrafı", value=para_txt, weight=round(w, 2)))
    # alıntı parmak izi: dilekçede atfın önündeki görselin OCR sözcükleri bu belgede ne ölçüde var?
    quote_txt = ""
    qv = a.quote_grams
    if len(qv) >= QUOTE_MIN_WORDS:
        cv = c.grams
        if len(cv) >= 3:  # metni okunamayan (boş OCR) sayfa hariç her aday alıntıyla sınanır
            contain = len(qv & cv) / len(qv)
            w = W_QUOTE * max(0.0, min(1.0, (contain - 0.2) / 0.6))
            applicable += W_QUOTE
            earned += w
            quote_txt = f"%{contain * 100:.0f}"
            ev.append(MatchEvidence(field="alıntı_benzerliği", value=quote_txt, weight=round(w, 2)))
            s.quote = contain
    # dosya adı (avukatlar dosyaları çoğu zaman açıklayıcı adlandırır: "haluk burcuoğlu mütalaa.pdf")
    file_txt = ""
    ftoks = _dosya_sozcukleri(c.doc)
    atoks = [w for w in dict.fromkeys(re.findall(r"[a-z]{4,}", fold_text(a.obj.title)))
             if w not in _STOP_TOKENS and w not in _FILE_STOP]
    fhit = [w for w in atoks if any(t[:5] == w[:5] for t in ftoks)]
    if fhit:
        w = W_FILE * min(1.0, len(fhit) / max(1, min(3, len(atoks))))
        applicable += W_FILE
        earned += w
        file_txt = ", ".join(fhit)
        ev.append(MatchEvidence(field="dosya_adı", value=file_txt, weight=round(w, 2)))
    # dosya adındaki açık ek etiketi ("Ek-5 ..."): başka bir ekin etiketini taşıyan dosya aleyhte sayılmaz
    fileno_txt = ""
    if c.file_annex is not None and c.file_annex == a.obj.annex_number:
        applicable += W_FILE_NO
        earned += W_FILE_NO
        s.multi_ok = True   # aynı etiketi taşıyan öbür dosyalar da aynı eke girebilir
        fileno_txt = f"Ek-{c.file_annex}"
        ev.append(MatchEvidence(field="dosya_adı_ek_no", value=fileno_txt, weight=W_FILE_NO))
    # gömme
    # anlamca en yakın ek: mutlak benzerlikler birbirine çok yakın (0,47-0,53) olsa da sıralama bilgi taşır
    # (farklı faturalar farklı eklere en yakın çıkar). Belgenin belirgin bir en yakın eki
    # varsa (fark >= EMB_RANK_MARGIN) o eke kanıt, diğerlerine eksik kanıt sayılır.
    if emb_rank is not None:
        applicable += W_EMB_RANK
        if emb_rank:
            earned += W_EMB_RANK
            ev.append(MatchEvidence(field="anlamsal_en_yakın", value="bu belgeye anlamca en yakın ek",
                                    weight=W_EMB_RANK))
    if emb_cos is not None:
        applicable += W_EMB
        w = W_EMB * max(0.0, min(1.0, (emb_cos - 0.35) / 0.30))
        earned += w
        if w > 0:
            ev.append(MatchEvidence(field="anlamsal_benzerlik", value=f"%{emb_cos * 100:.0f}", weight=round(w, 2)))

    value = (earned / applicable * 100.0) if applicable else 0.0
    # gömme bileşenleri "kanıt sayısı" hesabına girmez (yalnız tutar + gömme = tek bileşenli kanıt)
    core_applicable = applicable - (W_EMB_RANK if emb_rank is not None else 0.0) - (W_EMB if emb_cos is not None else 0.0)
    # yalnız bilgisiz (başlığı salt "Ek-3" olan: türü ve ayırt edici başlık sözcüğü yok) eklerde uygulanır;
    # başlığı olan eklerde tutar + gömme birlikte yeterli kanıt sayılmaya devam eder
    bare = not a.types and not a.token_rx
    if not CORE_CAP or not bare:
        core_applicable = applicable
    core_ev = [e for e in ev if not CORE_CAP or not bare or e.field not in ("anlamsal_benzerlik", "anlamsal_en_yakın")]
    if applicable and core_applicable <= max(W_TYPE, W_DATE, W_AMOUNT) + 1e-9 and len(core_ev) <= 1:
        value = min(value, 70.0)  # tek bileşenli kanıt güçlü sayılmaz
    # Yalnız "belge türü tuttu" ve dilekçede bu türden 3+ ek var (ör. birçok ek "fatura"): tür hangi ek olduğunu
    # söylemez; eşik altında kalır, karar diğer kanıtlara / yapay zekâ seçimine bırakılır. Eşleşen tür dilekçede
    # yalnız bu ekte geçiyorsa ("sevk irsaliyesi ve fatura" ↔ irsaliye belgesi) tür ayırt edicidir.
    positive = {e.field for e in ev if e.weight > 0 and e.field not in ("anlamsal_benzerlik", "anlamsal_en_yakın")}
    matched_types = a.types & c.types
    shared = min((a.type_count.get(t, a.type_shared) for t in matched_types), default=a.type_shared) \
        if TYPE_PER_MATCH else a.type_shared
    if positive <= {"belge_türü", "yaygın_tür"} and shared >= 3:
        value = min(value, 55.0)
    if fileno_txt and not s.conflict:
        value = max(value, FILE_NO_FLOOR)   # açık etiket: diğer (başlık/tür) eksiklikleri eşleşmeyi düşürmesin
    s.value = round(min(100.0, value), 1)
    s.evidence = ev

    parts = []
    if d_txt and amt_txt:
        parts.append(f"Tarih {d_txt} ve {amt_txt} tutarı eşleşti")
    elif d_txt:
        parts.append(f"Tarih {d_txt} eşleşti")
    elif amt_txt:
        parts.append(f"{amt_txt} tutarı eşleşti")
    if sum_desc and not exact:
        parts.append(f"Tutar toplamı eşleşti ({sum_desc})")
    if typ_txt:
        parts.append(f"belge türü uyumlu ({typ_txt})")
    if tok_txt:
        parts.append(f"başlık sözcükleri bulundu ({tok_txt})")
    if file_txt:
        parts.append(f"dosya adı uyumlu ({file_txt})")
    if fileno_txt:
        parts.append(f"dosya adı ek numarasını taşıyor ({fileno_txt})")
    if quote_txt:
        parts.insert(0, f"dilekçedeki alıntı görseliyle örtüşme {quote_txt}")
    if para_txt:
        parts.append(f"atıf paragrafındaki ifadeler belgede geçiyor ({para_txt})")
    if case_txt:
        parts.insert(0, f"esas/karar numarası eşleşti ({case_txt})")
    if time_txt:
        parts.insert(0, f"saat {time_txt} eşleşti")
    if emb_cos is not None and emb_cos >= 0.5:
        parts.append(f"anlamsal benzerlik %{emb_cos * 100:.0f}")
    text = "; ".join(parts) or "Anlamlı bir eşleşme kanıtı bulunamadı"
    s.rationale = text[0].upper() + text[1:]
    return s


def _embeddings(annexes: list[_Annex], cands: list[_Cand]) -> Optional[dict[tuple[int, int], float]]:
    try:
        if not ollama_client.is_available():
            return None
        texts = [f"{a.obj.title}. {a.obj.evidence_subject[:300]}" for a in annexes]
        texts += [f"{c.seg.title}. {c.seg.summary} {c.text[:1200]}" for c in cands]
        vecs = ollama_client.embed(texts)
    except (ollama_client.OllamaUnavailableError, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, ollama_client.OllamaTimeoutError):
            log.warning("Yerel yapay zekâ yanıt vermedi; kural tabanlı eşleştirme ile devam edildi (%s)", gizli_hata(exc))
        else:
            log.info("Gömme kullanılamadı: %s", gizli_hata(exc))
        return None
    import math

    def cos(x, y):
        nx, ny = math.sqrt(sum(v * v for v in x)), math.sqrt(sum(v * v for v in y))
        return sum(p * q for p, q in zip(x, y)) / (nx * ny) if nx and ny else 0.0

    na = len(annexes)
    return {(i, j): cos(vecs[i], vecs[na + j]) for i in range(na) for j in range(len(cands))}


def _llm_check(a: _Annex, c: _Cand) -> Optional[tuple[bool, float]]:
    """Kararsız çiftlerde hakemlik. Az sayıda çağrı olduğundan doğruluk için büyük model kullanılır
    (küçük model 'Konteyner Hizmet Faturaları' ile 'Container Handling Fee' faturasını eşleştiremedi)."""
    prompt = (
        "Bir dilekçede atıf yapılan ek ile müvekkil klasöründeki bir belge veriliyor. Bu belge, bu ekin "
        "kapsamına giriyor mu? Ek birden fazla belgeden oluşabilir (ör. 'faturalar'); belge yabancı dilde "
        "olabilir, anlamca karşılaştır.\n"
        f"EK: {a.obj.title} | {a.obj.evidence_subject[:250]}\n"
        f"BELGE: {c.seg.title} | {c.text[:600]}\n"
        'Yalnızca JSON: {"match": true|false, "confidence": 0-100}'
    )
    try:
        data = ollama_client.generate_json(prompt, model=ollama_client.active_verify_model())
        return bool(data.get("match")), max(0.0, min(100.0, float(data.get("confidence", 70))))
    except (ollama_client.OllamaUnavailableError, ValueError, TypeError, AttributeError) as exc:
        log.info("LLM eşleştirme kontrolü atlandı: %s", gizli_hata(exc))
        return None


LLM_APPROVE_MIN_RULE = 20.0   # modelin "evet" demesi için adayın gömme dışı kural kanıtı toplamı en az bu kadar olmalı


def _rule_weight(sc: "_Score") -> float:
    """Gömme/yaygınlık dışı kural kanıtlarının ağırlık toplamı."""
    return sum(e.weight for e in sc.evidence if e.field not in _WEAK_FIELDS)


def _has_solid_rule(sc: "_Score") -> bool:
    """Tutar, tarih, esas no, saat … gibi somut kural kanıtı var mı (gömme/tür/paragraf sözcüğü dışında)?"""
    return any(e.weight > 0 and e.field.split(" ")[0] in _RULE_SOLID_BASE for e in sc.evidence)


def _approved_value(raw: float, threshold: float, conf: float) -> float:
    """Modelin "evet"i bir çifti eşiğin hemen üstüne taşır AMA kural puanı sıralamasını korur.

    Eski biçim ``max(raw, eşik + güven*0,1)`` aynı eke "evet" alan birden çok adayın puanını aynı değere
    düzleştiriyordu; bire bir atama berabereliği ilk sıradakiyle bozuyordu (az farkla önde olan doğru belge
    yanlış belge ile eşitlenip kaybedebiliyordu). Burada artış ham puanla monoton; modelin güveni yalnız
    ikincil berabere bozucudur (en çok 0,1 puan)."""
    lift = threshold + 2.0 + 0.25 * max(0.0, raw - (threshold - 12.0))
    return round(min(100.0, max(raw, lift)) + max(0.0, min(100.0, conf)) / 1000.0, 3)


EXTRA_RIVAL_BELOW = 10.0   # rakip ekin puanı eşikten en çok bu kadar düşükse "makul alternatif" sayılır
EXTRA_RIVAL_GAP = 20.0     # ikinci belge olarak girecek ekin rakibe üstünlüğü bu farktan azsa belirsiz


def _extra_doc_contested(annexes: list["_Annex"], scores: dict, ai: int, ci: int, threshold: float) -> bool:
    """Dolu bir eke ÇOĞUL başlık kuralıyla ikinci belge olarak girecek aday, başka bir eke de makul uyuyorsa
    (eşiğin en çok 10 puan altı) ve üstünlüğü az ise (< 20 puan) belirsizdir: açıkta bırakılır. Somut kural kanıtı
    (tutar, tarih, esas no …), açık ek etiketi (``multi_ok``) ya da çok yüksek puan varsa kural uygulanmaz.
    (ör. "Faturalar" ekine, aslında "sevk irsaliyesi ve fatura" ekinin faturası olan belge, yalnız tür +
    gömme sırası ile ikinci belge diye katılmıştı; kural yolu bu belgeyi açıkta bırakıyordu.)"""
    sc = scores[(ai, ci)]
    if sc.multi_ok or sc.value >= EXTRA_DOC_MIN_SCORE or _has_solid_rule(sc):
        return False
    rival = max((scores[(b.index, ci)].value for b in annexes if b.index != ai), default=0.0)
    return rival >= threshold - EXTRA_RIVAL_BELOW and sc.value - rival < EXTRA_RIVAL_GAP


def _hard_weight(sc: "_Score") -> float:
    return sum(e.weight for e in sc.evidence if e.weight > 0 and e.field.split(" ")[0] in _LEFTOVER_HARD_FIELDS)


def _hard_rival(annexes: list["_Annex"], scores: dict, ai: int, ci: int) -> bool:
    """``ci`` parçasında başka bir ekin sert kural kanıtı (tutar/tarih/esas no/saat/alıntı/yazar/dosya ek no),
    ``ai`` ekinin sert kanıtından AĞIR mı?"""
    mine = _hard_weight(scores[(ai, ci)])
    return any(_hard_weight(scores[(b.index, ci)]) > mine for b in annexes if b.index != ai)


def _independent_rule_evidence(sc: "_Score") -> bool:
    """Tam ağırlıklı belge türü + başlık sözcüklerinin çoğu birlikte tutuyorsa iki bağımsız kural kanıtı vardır;
    küçük model tek başına reddedemez (gerçek ortamda 7B model tür + başlık sözcüğü tutan bir adaya %85 güvenle 'hayır' demişti)."""
    ev = {e.field: e.weight for e in sc.evidence}
    return ev.get("belge_türü", 0.0) >= W_TYPE and ev.get("başlık_sözcükleri", 0.0) >= 0.6 * W_TOKENS


CORE_CAP = True          # tek bileşenli kanıt sınırı gömme bileşenlerini saymaz
TYPE_PER_MATCH = True    # tür paylaşımı eşleşen türe göre (yalnız dilekçede 3+ ekte geçen tür zayıf kanıt)
_NEAR_SAME_TYPES = {frozenset({"Fatura", "Makbuz"})}  # e-Serbest Meslek Makbuzu avukatın faturasıdır
ELIM_MAX_THRESHOLD = 70.0   # kullanıcı eşiği bundan yüksekse (sıkı mod) eleme yapılmaz
ELIM_MAX = 3            # eleme yalnız boş ek ve atanmamış aday sayısı en çok bu kadarsa
ELIM_RIVAL_GAP = 5.0    # başka bir ek bu belgeye bu farktan fazla iyi uyuyorsa eleme yapılmaz
ELIM_MIN_SCORE = 30.0  # eleme turunda en düşük puan
RERANK_K = 3             # modele gösterilen aday sayısı
LLM_CHECK_ENABLED = True    # kararsız çiftlerde tekli model hakemliği (ölçüm düzeneği ablation için kapatılabilir)
LLM_RERANK_ENABLED = True   # boş eklerde adaylar arası model seçimi (ablation için kapatılabilir)
RERANK_MAX_CALLS = 10    # çalışma başına üst sınır (büyük model ~10-20 sn/çağrı)
RERANK_MIN_SCORE = 8.0   # bundan zayıf adaylar modele gösterilmez (bilgisiz atıflarda puanlar çok düşük)
RERANK_MIN_CONF = 80.0   # modelin seçimi ancak bu güvenle kabul edilir
RERANK_MIN_CONF_SOLID = 50.0   # seçilen adayın kural tabanlı somut kanıtı da varsa
RERANK_MIN_CONF_BARE = 90.0    # seçilen adayın somut kanıtı hiç yoksa (yalnız gömme / tek sözcük) gereken güven
RERANK_NO_EVIDENCE_MAX_PAGES = 3    # somut kanıtsız aday modelin seçimiyle en çok bu kadar sayfaysa atanır (K25: 10 -> 3; 7 sayfalık yanlış seçim)
RERANK_RIVAL_GAP = 10.0       # aday başka bir boş eke kurallara göre bu kadar daha çok uyuyorsa seçim reddedilir
RERANK_TIE_GAP = 3.0          # somut kanıtsız seçim, başka bir adayın puanından en çok bu kadar yüksekse belirsizdir
RERANK_NAMED_MIN = 50.0      # iki ek aynı belgeyi bu güvenle adlandırırsa ve somut kural kanıtı yoksa belirsizdir (atanmaz)


def _cand_brief(c: _Cand, n: int = 450) -> str:
    subj = _subject(c)
    head = re.sub(r"\s+", " ", c.text[:n]).strip()
    return (f"[{c.doc.original_name}, s.{c.seg.page_start + 1}-{c.seg.page_end + 1}"
            + (f", konu: {subj}" if subj else "") + f"] {head}")


def _join_plural_runs(annexes: list[_Annex], cands: list[_Cand], scores: dict, assigned: dict[int, int],
                      members: dict[int, list[int]], threshold: float) -> None:
    """Çoğul ekin ("emsal fatura örnekleri") eşleşmiş parçasına bitişik, aynı türden ve başka hiçbir eke eşiği
    geçecek kadar uymayan atanmamış parçalar ayrı belge olarak o eke katılır (ör. farklı firmaların emsal
    faturaları, karşılaştırma tablosunun hemen önünde açıkta kalabiliyor). Sıkı modda uygulanmaz."""
    if threshold > ELIM_MAX_THRESHOLD:
        return
    sibs_of: dict[str, list[int]] = {}
    for ci, c in enumerate(cands):
        sibs_of.setdefault(c.doc.id, []).append(ci)
    for ai, mem in list(members.items()):
        a = annexes[ai]
        if not a.plural or not a.types:
            continue
        for ci in list(mem):
            sib = sorted(sibs_of[cands[ci].doc.id], key=lambda x: cands[x].seg.page_start)
            pos = sib.index(ci)
            for step in (-1, 1):
                j = pos + step
                while 0 <= j < len(sib):
                    nj = sib[j]
                    sc = scores[(ai, nj)]
                    if nj in assigned or not (cands[nj].types & a.types) or sc.value < PLURAL_RUN_MIN \
                            or sc.conflict or sc.vetoed \
                            or any(scores[(b.index, nj)].value >= threshold for b in annexes if b.index != ai):
                        break
                    sc.rationale += "; çoğul ekin eşleşen belgesine bitişik aynı türden belge, kontrol edin"
                    assigned[nj] = ai
                    members[ai].append(nj)
                    j += step


def _llm_rerank(annexes: list[_Annex], cands: list[_Cand], scores: dict, assigned: dict[int, int],
                members: dict[int, list[int]], threshold: float) -> None:
    try:
        if not ollama_client.is_available():
            return
    except Exception:  # noqa: BLE001
        return
    jobs = []
    for a in annexes:
        if members.get(a.index):
            continue   # yalnız boş ekler: dolu ekte model seçimi ölçümde doğru eşleşmeleri de bozdu
        ranked = sorted(((scores[(a.index, ci)].value, ci) for ci in range(len(cands))
                         if ci not in assigned
                         and scores[(a.index, ci)].value >= RERANK_MIN_SCORE and not scores[(a.index, ci)].conflict),
                        reverse=True)[:RERANK_K]
        if ranked:
            jobs.append((-ranked[0][0], a, [ci for _, ci in ranked]))
    def accept(a: _Annex, ci: int, conf: float) -> None:
        sc = scores[(a.index, ci)]
        if assigned.get(ci) == a.index:
            sc.value = max(sc.value, threshold + 5)
            sc.rationale += "; yerel yapay zekâ adaylar arasından bu belgeyi seçti"
            return
        # eke daha önce verilmiş (zayıf) belge geri alınır; seçilen belge eklenir
        for old in list(members.get(a.index, [])):
            if old != ci and scores[(a.index, old)].value < threshold + 10:
                members[a.index].remove(old)
                assigned.pop(old, None)
        sc.value = max(sc.value, threshold + 2)
        sc.evidence.append(MatchEvidence(field="yapay_zekâ_seçimi", value=f"güven %{conf:.0f}", weight=0.0))
        sc.rationale += "; kanıt zayıftı, yerel yapay zekâ adaylar arasından bu belgeyi seçti — kontrol edin"
        sc.scattered = True   # gösterilen güven "Kontrol edin" ile sınırlı kalsın
        assigned[ci] = a.index
        members.setdefault(a.index, []).append(ci)
        log.info("EK-%s: yapay zekâ %s belgesini seçti (güven %.0f)", a.number, cands[ci].doc.original_name, conf)

    calls = 0
    named: dict[int, set[int]] = {}   # aday -> onu (güven >= RERANK_NAMED_MIN) seçen ekler (reddedilen seçimler dahil)
    pending: list[tuple[_Annex, int, float]] = []   # somut kural kanıtı olmayan seçimler: döngü sonunda uygulanır
    for _, a, cis in sorted(jobs, key=lambda j: j[0]):
        if calls >= RERANK_MAX_CALLS:
            break
        # Bu döngüde başka bir eke verilmiş aday yeniden sunulmaz (bir eke seçilen belge sonraki
        # soruda tekrar seçilip ilk ekten alınıyordu)
        cis = [ci for ci in cis if ci not in assigned]
        if not cis:
            continue
        calls += 1
        ctx = " / ".join(dict.fromkeys(r.context.strip() for r in a.obj.references if r.context))[:700]
        # Kural tabanlı somut kanıt (tutar, tarih …) da gösterilir: taranmış tablonun ilk 450 karakteri sütun sütun
        # tarih/ad listesidir, eşleşen tutar görünmüyor.
        def facts(ci: int) -> str:
            ev = [f"{e.field}: {e.value}" for e in scores[(a.index, ci)].evidence
                  if e.weight > 0 and e.field in _RULE_SOLID | {"başlık_sözcükleri", "belge_türü"}]
            return f" (bu eke uyan bulgular: {'; '.join(ev)})" if ev else ""
        opts = "\n".join(f"{i}) {_cand_brief(cands[ci])}{facts(ci)}" for i, ci in enumerate(cis))
        prompt = (
            "Bir dilekçede bir ekten söz ediliyor. Aşağıdaki aday belgelerden HANGİSİ bu ektir? Belgeler yabancı "
            "dilde olabilir; anlamca karşılaştır (tarih, kişi/şirket, tutar, konu, olay sırası). Taranmış belgede "
            "Excel tablosu / liste başlıksız, satır satır tarih ve sayılar olarak görünür; böyle bir aday 'tablo', "
            "'liste', 'excel' diye anılan eke uyabilir. Hiçbiri uymuyorsa -1 ver; emin değilsen düşük güven ver.\n"
            f"EK-{a.number}: {a.obj.title}\nDİLEKÇEDEKİ ATIF: {ctx}\n\nADAYLAR:\n{opts}\n\n"
            'Yalnızca JSON: {"choice": <aday no veya -1>, "confidence": 0-100}'
        )
        try:
            data = ollama_client.generate_json(prompt, model=ollama_client.active_verify_model())
            choice, conf = int(data.get("choice", -1)), float(data.get("confidence", 0))
        except (ollama_client.OllamaUnavailableError, ValueError, TypeError, AttributeError) as exc:
            log.info("Yapay zekâ seçimi atlandı: %s", gizli_hata(exc))
            continue
        # Seçilen adayın kural tabanlı somut kanıtı (tutar, tarih, esas no …) varsa model + kural birlikte yeterli:
        # daha düşük model güveni kabul edilir (gösterilen güven yine "Kontrol edin").
        solid = 0 <= choice < len(cis) and any(e.weight > 0 and e.field in _RULE_SOLID
                                               for e in scores[(a.index, cis[choice])].evidence)
        if 0 <= choice < len(cis) and conf >= RERANK_NAMED_MIN:
            named.setdefault(cis[choice], set()).add(a.index)
        # Kanıt ne kadar zayıfsa model o kadar emin olmalı: somut kural kanıtı 50, zayıf kural kanıtı 80, hiç somut kanıt
        # yoksa (yalnız gömme / tek sözcüklük paragraf eşleşmesi) 90. 7B model kanıtsız adaya %85 güvenle yanlış ek
        # seçebiliyor (aynı yazışmayı iki ayrı eke yüksek güvenle seçebiliyor).
        bare = 0 <= choice < len(cis) and not any(
            e.weight > 0 and e.field not in _WEAK_FIELDS
            and not (e.field == "atıf_paragrafı" and len(e.value.split(",")) < 2)
            for e in scores[(a.index, cis[choice])].evidence)
        need = RERANK_MIN_CONF_SOLID if solid else (RERANK_MIN_CONF_BARE if bare else RERANK_MIN_CONF)
        if not (0 <= choice < len(cis)) or conf < need:
            log.info("EK-%s: yapay zekâ adaylardan birini seçmedi (seçim %s, güven %.0f)", a.number, choice, conf)
            continue
        ci = cis[choice]
        sc = scores[(a.index, ci)]
        # Hiçbir somut kanıtı olmayan (yalnız anlamsal benzerlik) BÜYÜK aday modelin seçimiyle de atanmaz
        # (çok sayfalı bir derleme yanlış eke yüksek güvenle seçilebiliyor).
        # Küçük belgede (ör. OCR'ı okunaksız kısa bir karar) model tek dayanaktır; "Kontrol edin" ile atanır.
        # Tek sözcüklük atıf paragrafı eşleşmesi (OCR'dan tesadüfen tutan bir sözcük) somut kanıt sayılmaz.
        if cands[ci].seg.page_count > RERANK_NO_EVIDENCE_MAX_PAGES \
                and not any(e.weight > 0 and e.field not in _WEAK_FIELDS
                            and not (e.field == "atıf_paragrafı" and len(e.value.split(",")) < 2)
                            for e in sc.evidence):
            log.info("EK-%s: yapay zekânın seçtiği %s belgesinin somut kanıtı yok, atanmadı", a.number,
                     cands[ci].doc.original_name)
            continue
        # Aday kurallara göre hâlâ boş olan başka bir eke açıkça daha çok uyuyorsa modelin seçimi kabul edilmez
        # (yalnız yer adı ve "dava" gibi genel sözcüklerle başka eke seçilebiliyordu).
        # Rakip yalnız boş ekler değil DOLU ekler de olabilir: aday, kapasite yüzünden (ek tek belge alıyor) açıkta
        # kalmış ama başka bir ekin eşiğini geçmişse, kanıtsız/zayıf kanıtlı bir boş eke TAŞINMAZ
        # (yalnız "bir ek tek belge" kuralıyla açıkta kalan belge, dilekçedeki
        # tesadüfi bir ek atfına model seçimiyle verilmesin). Kural yolunun yanlış 0 verdiği yerde model
        # sayfayı başka eke götürmez; emin değilse açıkta kalır.
        rival = max((scores[(b.index, ci)].value for b in annexes if b.index != a.index), default=0.0)
        if rival >= sc.value + RERANK_RIVAL_GAP:
            log.info("EK-%s: yapay zekânın seçtiği %s başka bir eke daha çok uyuyor (%%%.0f > %%%.0f), atanmadı",
                     a.number, cands[ci].doc.original_name, rival, sc.value)
            continue
        # Somut kanıtsız seçim, gösterilen başka bir adayla kural puanı neredeyse eşitse yazı-yazıya bir yazı-tura'dır:
        # model yalnız ilk karakterleri okuyup aynı şablondaki belgelerden birini seçer (puanları neredeyse
        # eşit, aynı türden belgelerden seçilen başka eke ait olabiliyor).
        # Eşit puanlı adaylar arasında modelin tek başına verdiği karar kabul edilmez; emin değilsek açıkta kalır.
        if not solid and any(scores[(a.index, other)].value >= sc.value - RERANK_TIE_GAP
                             for other in cis if other != ci):
            log.info("EK-%s: yapay zekânın seçtiği %s belgesinin kural puanı başka adaylarla eşit (±%.0f) ve somut "
                     "kanıtı yok, atanmadı", a.number, cands[ci].doc.original_name, RERANK_TIE_GAP)
            continue
        if solid:
            accept(a, ci, conf)
        else:
            # Somut kural kanıtı olmayan seçim hemen uygulanmaz: başka bir ek de aynı belgeyi seçerse ikisi de
            # belirsizdir (küçük model aynı yazışmayı iki ek için de
            # seçebiliyor) ve belge açıkta kalır.
            pending.append((a, ci, conf))
    for a, ci, conf in pending:
        others = named.get(ci, set()) - {a.index}
        if others:
            log.info("EK-%s: yapay zekâ %s belgesini seçti ama başka bir ek de aynı belgeyi seçti; belirsiz, atanmadı",
                     a.number, cands[ci].doc.original_name)
            continue
        if ci in assigned and assigned[ci] != a.index:
            continue
        accept(a, ci, conf)


_SUBJECT_RX = re.compile(r"^\s*(?:subject|konu)\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_REPLY_PREFIX = re.compile(r"^\s*(?:(?:re|fw|fwd|ynt|ilt|aw|wg|tr)\s*:\s*|\[[^\]]*\]\s*)+", re.IGNORECASE)


def _subject(c: _Cand) -> str:
    m = _SUBJECT_RX.search(c.text[:3000])
    return m.group(1).strip()[:120] if m else ""


def _thread_key(c: _Cand) -> str:
    """Aynı yazışmanın e-postaları için anahtar: RE:/FW:/YNT: önekleri atılmış, katlanmış konu."""
    s = _REPLY_PREFIX.sub("", _subject(c))
    k = re.sub(r"[^a-z0-9]+", " ", fold_text(s)).strip()
    return k if len(k) >= 6 else ""


# yalnız açıkça ÇOĞUL atıflar: tek bir e-postayı anan ek aynı zincirin diğer e-postalarını almaz
_THREAD_CUE = re.compile(r"yazismalar|yazisma kayit|e[ -]?postalar|mailler|kayitlari|correspondence")


def match_annexes_with_ids(analysis: PetitionAnalysis, docs: list[ClientDocument], threshold: float = 60.0,
                           use_llm: bool = True, numbering: Optional[dict[str, int]] = None
                           ) -> tuple[MatchingReport, dict[str, str]]:
    """``match_annexes`` ile aynı; ek olarak {MatchResult.id: PetitionAnnex.id} döndürür."""
    for d in docs:
        if d.file_type not in _CONTAINERS and d.page_count > 0 and not d.segments:
            segment_all([d], use_llm=False)
    for d in docs:
        _merge_compilation(d)
    annexes = _build_annexes(analysis, numbering)
    for a in annexes:
        a.type_shared = sum(1 for b in annexes if a.types and b.types & a.types) or 1
        a.type_count = {t: sum(1 for b in annexes if t in b.types) for t in a.types}
        a.common_dates = {d for d in a.obj.expected_dates
                          if sum(1 for b in annexes if d in b.obj.expected_dates) >= COMMON_DATE_ANNEXES}
    cands = _build_cands(docs)
    _build_para_info(annexes, cands)
    _drop_common_tokens(annexes, cands)
    sum_desc = _sum_matches(annexes, cands)
    emb = _embeddings(annexes, cands)

    rank: dict[int, dict[int, bool]] = {}
    if emb and len(annexes) >= 2:
        for ci in range(len(cands)):
            sims = sorted(((emb[(a.index, ci)], a.index) for a in annexes), reverse=True)
            if sims[0][0] - sims[1][0] >= EMB_RANK_MARGIN:
                rank[ci] = {a.index: a.index == sims[0][1] for a in annexes}
    scores: dict[tuple[int, int], _Score] = {}
    pscale = _para_scales(annexes, cands)
    for a in annexes:
        for ci, c in enumerate(cands):
            sc = _score_pair(a, c, sum_desc.get((a.index, ci)), emb.get((a.index, ci)) if emb else None,
                             rank.get(ci, {}).get(a.index), pscale.get((a.index, ci), 1.0))
            if sc.conflict:
                sc.value = min(sc.value, round(0.8 * threshold, 1))
            if _dilekce_engeli(a, c):
                # Dilekçe biçimli başka belge: hiçbir yol (açık ara, eleme, yapay zekâ seçimi, ek kapsamı) eke sokmasın
                sc.value = 0.0
                sc.conflict = sc.vetoed = True
                sc.rationale = ("Dilekçe biçimli belge (mercie hitap + vekil imzası); ek bir dilekçeyi anmıyor ve dosya "
                                "adı bu ekin numarasını taşımıyor")
            scores[(a.index, ci)] = sc

    # belirsiz çiftlerde LLM hakemliği (segment başına en iyi aday)
    if use_llm and LLM_CHECK_ENABLED and cands and annexes:
        try:
            llm_ok = ollama_client.is_available()
        except Exception:  # noqa: BLE001
            llm_ok = False
        if llm_ok:
            for ci, c in enumerate(cands):
                best = max(annexes, key=lambda a: (scores[(a.index, ci)].value, -a.index))
                sc = scores[(best.index, ci)]
                # Dilekçede aynı türden 3+ ek varken tekli "bu belge bu eke uyuyor mu?" sorusu neredeyse her
                # faturaya "evet" diyor (aynı türden faturalar yanlış eke onaylanabiliyor). Bu durumda karar
                # adaylar arası seçime (_llm_rerank) bırakılır.
                # Ret yönü (veto) ise korunur: aynı türden onlarca fatura parçası yalnız tür + zayıf sözcükle eşiği
                # geçiyor; veto kapatılınca yanlış eşleşme kat kat artıyor. Yalnız "onay" (puanı yükseltme) kapatılır.
                veto_only = best.type_shared >= 3
                if threshold - 12 <= sc.value < threshold + 8:
                    verdict = _llm_check(best, c)
                    if verdict is None:
                        continue
                    ok, conf = verdict
                    if ok:
                        if veto_only:
                            continue
                        # K25: model tek başına onay veremez; kural tabanlı (gömme dışı) kanıtı da olmalı. 7B hakem,
                        # yalnız zayıf sözcük ipucu taşıyan bir sayfa kümesine %95 güvenle "evet" diyebiliyordu.
                        if _rule_weight(sc) < LLM_APPROVE_MIN_RULE:
                            continue
                        # Büyük parça yalnız zayıf kural kanıtıyla (tür / atıf paragrafı sözcükleri) modelin "evet"iyle
                        # atanmaz: yanlış onay çok sayfayı birden yanlış eke götürür (tek kanıtı paragraf sözcükleri olan
                        # uzun bir yazışmaya küçük model "evet" diyebiliyor). Seçim yolundaki
                        # (RERANK_NO_EVIDENCE_MAX_PAGES) kuralın aynısı.
                        if c.seg.page_count > RERANK_NO_EVIDENCE_MAX_PAGES and not _has_solid_rule(sc):
                            log.info("Model onayı büyük (%d sayfa) ve yalnız zayıf kanıtlı parça için kabul edilmedi",
                                     c.seg.page_count)
                            continue
                        sc.value = _approved_value(sc.value, threshold, conf)
                        sc.rationale += "; yerel model eşleşmeyi doğruladı"
                    elif not any(e.field in _RULE_SOLID or (e.field == "atıf_paragrafı" and e.weight >= 25)
                                 for e in sc.evidence) \
                            and not _independent_rule_evidence(sc) \
                            and not (best.plural and not veto_only
                                     and any(e.field == "belge_türü" and e.weight > 0 for e in sc.evidence)):
                        # Çoğul ekin ("Konteyner Hizmet Faturaları") türü uyan üyesini model tek başına reddedemez:
                        # 14B model "Container Handling & Storage Fee" faturasını %80 güvenle reddediyordu (kabul testi).
                        # Model belgenin yalnız ilk 600 karakterini görür (taranmış tabloda anlamsız); tutar / tarih /
                        # güçlü atıf paragrafı gibi kural tabanlı somut kanıtı olan çifti yalnız o reddedemez.
                        sc.value = min(sc.value, round(threshold - 1, 1))
                        sc.vetoed = True

    # 1. aşama: her eke en çok bir belge, toplam güveni en yüksek bire bir atama (açgözlü atama, iki eke de
    #    uyan bir belgeyi ilk eke verip ikinci eki boş bırakabiliyordu).
    assigned: dict[int, int] = {}
    members: dict[int, list[int]] = {}
    weight = [[scores[(a.index, ci)].value if scores[(a.index, ci)].value >= threshold else 0.0
               for ci in range(len(cands))] for a in annexes]
    for ai, ci in _max_assignment(weight):
        assigned[ci] = ai
        members.setdefault(ai, []).append(ci)
    # 1b. aşama: hâlâ boş olan ekler, eşiği geçen atanmamış adaylarla ikinci bir bire bir turda doldurulur.
    #    (Aksi hâlde çok sayfalı bir masraf derlemesi, kendi belgesini zaten almış "faturalar" ekine
    #    fazladan belge olarak gidiyor, asıl eki boş kalıyor.)
    empty = [a for a in annexes if a.index not in members]
    free = [ci for ci in range(len(cands)) if ci not in assigned]
    if empty and free:
        w2 = [[scores[(a.index, ci)].value if scores[(a.index, ci)].value >= threshold
               and not scores[(a.index, ci)].vetoed else 0.0 for ci in free] for a in empty]
        for i, j in _max_assignment(w2):
            assigned[free[j]] = empty[i].index
            members.setdefault(empty[i].index, []).append(free[j])
    # 2. aşama: kalan belgeler, çoklu belge kabul eden eklere (çoğul başlık, tutar toplamı, çok yüksek skor)
    pairs = sorted(((sc.value, ai, ci) for (ai, ci), sc in scores.items()), key=lambda t: (-t[0], t[1], t[2]))
    for value, ai, ci in pairs:
        if value < threshold or ci in assigned:
            continue
        a = annexes[ai]
        if members.get(ai) and not (a.plural or scores[(ai, ci)].multi_ok or value >= EXTRA_DOC_MIN_SCORE):
            continue
        if members.get(ai) and _extra_doc_contested(annexes, scores, ai, ci, threshold):
            continue
        # Ekler birlikte dağıtılır: dolu eke ikinci belge olmak, belgenin makul uyduğu BOŞ bir eki boşa düşürmemeli
        # (yoksa sonraki ek boş kalabiliyor). Açık ek etiketi (dosya adı) varsa uygulanmaz.
        # Yalnız belge o boş ekin en iyi (atanmamış) adayıysa: boş eki başka bir belge zaten daha iyi karşılıyorsa
        # bu belge dolu eke ikinci belge olabilir (ör. proforma fatura).
        if members.get(ai) and not scores[(ai, ci)].multi_ok and cands[ci].file_annex != a.number \
                and any(not members.get(b.index) and not scores[(b.index, ci)].conflict
                        and scores[(b.index, ci)].value >= threshold - EXTRA_RIVAL_BELOW
                        and scores[(b.index, ci)].value >= max(
                            (scores[(b.index, x)].value for x in range(len(cands)) if x not in assigned and x != ci),
                            default=0.0)
                        for b in annexes if b.index != ai):
            continue
        assigned[ci] = ai
        members.setdefault(ai, []).append(ci)

    # Açık ara en iyi aday: eki boş kalan bir ekte en iyi aday eşiğin biraz altında ama rakiplerinden belirgin
    # biçimde ayrışıyor ve en az iki somut kanıtı varsa atanır (gösterilen güven düşük kalır: "Kontrol edin").
    # Boş ek, kullanıcının "bu ek nerede?" diye klasörü taramasından daha kötüdür.
    ad_kokleri = [{t[:5] for t in _dosya_sozcukleri(d)} for d in docs if d.file_type not in _CONTAINERS]

    def ayirt_etmez(w: str, ortak: set[str]) -> bool:
        """Dosya adındaki sözcük bilgi taşımıyor: türün adı ("fatura_012.pdf") ya da klasördeki dosyaların çoğunda var."""
        n = sum(w[:5] in kokler for kokler in ad_kokleri)
        return bool({t for _, t in types_in(w)} & ortak) or (n >= COMMON_MIN_DOCS and n > COMMON_DF * len(ad_kokleri))

    def ayri_kanit(a: _Annex, x: int) -> bool:
        """Türden başka somut kanıt var mı?"""
        ortak = a.types & cands[x].types
        return any(e.weight > 0 and e.field not in _WEAK_FIELDS and e.field != "belge_türü"
                   and not (e.field == "dosya_adı" and all(ayirt_etmez(w, ortak) for w in e.value.split(", ")))
                   for e in scores[(a.index, x)].evidence)

    for a in annexes:
        if members.get(a.index):
            continue
        ranked = sorted(((scores[(a.index, ci)].value, ci) for ci in range(len(cands)) if ci not in assigned),
                        reverse=True)
        if not ranked:
            continue
        best_v, ci = ranked[0]
        second = ranked[1][0] if len(ranked) > 1 else 0.0
        own: list[int] = []   # çoğul ekte en çok bu eke uyan diğer adaylar (aynı ekin öbür belgeleri rakip değildir)
        if a.plural and threshold <= ELIM_MAX_THRESHOLD:   # sıkı modda (yüksek eşik) uygulanmaz
            def top_annex(x: int) -> int:
                return max(annexes, key=lambda b: (scores[(b.index, x)].value, -b.index)).index
            own = [x for v, x in ranked[1:] if top_annex(x) == a.index]
            second = max((v for v, x in ranked[1:] if x not in own), default=0.0)
            # Benzerlik ölçümü yokken (Ollama kapalı) aynı türden belgelerin hepsi aynı puanı alır. Dilekçede o türden başka
            # ek de varsa yalnız türü tutan belgeler bu eke doldurulmaz; hangisinin olduğu bilinemez, açıkta kalırlar.
            if own and emb is None and a.type_shared >= 2:
                if not ayri_kanit(a, ci):
                    continue
                own = [x for x in own if ayri_kanit(a, x)]
        sc = scores[(a.index, ci)]
        solid = {e.field.split(" ")[0] for e in sc.evidence if e.weight > 0 and e.field not in _WEAK_FIELDS}
        # Başlıkta 3+ ayırt edici sözcük tam tutuyor ve rakipten çok açık ayrışıyorsa tek kanıt türü de yeter
        # (ör. resmî bir makbuz).
        many_tokens = any(e.field == "başlık_sözcükleri" and e.weight >= W_TOKENS and len(e.value.split(",")) >= 3
                          for e in sc.evidence) and best_v - second >= 2 * WINNER_MARGIN
        if best_v >= WINNER_MIN and best_v - second >= WINNER_MARGIN and (len(solid) >= 2 or many_tokens) \
                and not sc.conflict and not sc.vetoed:
            sc.rationale += f"; eşik altında ama açık ara en uygun aday (ikinci aday %{second:.0f}), kontrol edin"
            assigned[ci] = a.index
            members.setdefault(a.index, []).append(ci)
            # Çoğul ekin ("yazısı ve ekleri") kendi somut kanıtı olan ve rakiplerden ayrışan öbür belgeleri de katılır
            for x in own:
                sx = scores[(a.index, x)]
                if sx.value >= WINNER_MIN and sx.value - second >= WINNER_MARGIN and not sx.conflict \
                        and not sx.vetoed and any(e.weight > 0 and e.field not in _WEAK_FIELDS
                                                  and e.field != "belge_türü" for e in sx.evidence):
                    sx.rationale += "; aynı ekin diğer belgesi, kontrol edin"
                    assigned[x] = a.index
                    members[a.index].append(x)

    # Çoğul ek zaten bir belgeyle doluysa da: aynı eke başlık sözcüklerinin çoğuyla (3+) uyan ve başka hiçbir eke
    # yaklaşmayan, eşik altı atanmamış belge ekin öbür belgesi olarak katılır ("yazısı ile Beyannamesi ile Alındısı":
    # tutar yazıda geçer, beyanname/alındıda geçmez). Yukarıdaki "açık ara en iyi aday" yalnız BOŞ ekler içindi.
    if threshold <= ELIM_MAX_THRESHOLD:
        for a in annexes:
            if not (a.plural and members.get(a.index)):
                continue
            for ci in range(len(cands)):
                if ci in assigned:
                    continue
                sx = scores[(a.index, ci)]
                rival_v = max((scores[(b.index, ci)].value for b in annexes if b is not a), default=0.0)
                many = any(e.field == "başlık_sözcükleri" and e.weight >= W_TOKENS and len(e.value.split(",")) >= 3
                           for e in sx.evidence)
                if many and sx.value >= WINNER_MIN and sx.value - rival_v >= WINNER_MARGIN                         and not sx.conflict and not sx.vetoed:
                    sx.rationale += "; çoğul ekin diğer belgesi (başlık sözcükleri uyuyor, başka ek yaklaşmıyor), kontrol edin"
                    assigned[ci] = a.index
                    members[a.index].append(ci)

    # Yerel büyük modelle seçim: kanıtın yetersiz kaldığı ekler (boş kalan ya da en iyi iki adayı başa baş olan)
    # için model, atıf cümlesini ve en iyi K adayın başını birlikte görüp hangisinin o ek olduğunu seçer.
    # Tek tek "uyuyor mu?" sorusundan (her belge bir şeye benzer) daha güvenilirdir; çağrı sayısı sınırlıdır.
    # Yapay zekâ seçiminden ÖNCE: aksi hâlde çoğul eke ait bu parçalar boş eklerin aday listesini doldurur
    # (asıl aday modele hiç gösterilemeyebilir).
    _join_plural_runs(annexes, cands, scores, assigned, members, threshold)
    if use_llm and LLM_RERANK_ENABLED and cands and annexes:
        _llm_rerank(annexes, cands, scores, assigned, members, threshold)

    # Eleme: hâlâ boş kalan ekler ile atanmamış adaylar arasında, zayıf da olsa uyumlu ve çelişmeyen çiftler
    # bire bir eşleştirilir (diğer ekler yerlerini bulduktan sonra "Emsal faturalar" gibi bilgisiz bir ek için
    # geriye kalan tek fatura). Gösterilen güven "Kontrol edin" ile sınırlıdır.
    empty = [a for a in annexes if not members.get(a.index)]
    free = [ci for ci in range(len(cands)) if ci not in assigned]
    # Yalnız az sayıda boş ek ve artık belge kaldığında (çok sayıdaysa "kalan" bilgi taşımaz, yanlış eşleşme riski artar).
    empty = [a for a in empty if a.types]
    free = [ci for ci in free if cands[ci].types]
    if empty and free and len(empty) <= ELIM_MAX and len(free) <= ELIM_MAX and threshold <= ELIM_MAX_THRESHOLD:
        def elim_ok(a: _Annex, ci: int) -> bool:
            sc = scores[(a.index, ci)]
            # türü uyan (ya da yakın) aday ve yalnız gömmeden ibaret olmayan kanıt gerekir
            if not (sc.value >= ELIM_MIN_SCORE and not sc.conflict and not sc.vetoed
                    and any(e.field == "belge_türü" and e.weight > 0 for e in sc.evidence)):
                return False
            # belge başka bir eke açıkça daha iyi uyuyorsa (o ek başka belgeyle dolu olsa da) eleme yapılmaz
            return all(scores[(b.index, ci)].value <= sc.value + ELIM_RIVAL_GAP for b in annexes if b is not a)

        w3 = [[scores[(a.index, ci)].value if elim_ok(a, ci) else 0.0 for ci in free] for a in empty]
        for i, j in _max_assignment(w3):
            a, ci = empty[i], free[j]
            sc = scores[(a.index, ci)]
            sc.value = max(sc.value, threshold)
            sc.rationale += "; eleme yoluyla: bu ek için kalan en uygun belge, kontrol edin"
            sc.scattered = True
            assigned[ci] = a.index
            members.setdefault(a.index, []).append(ci)

    # "X ve ekleri (A, B, C belgeleri)": ana belgesi eşleşmiş ekin listesinde adı geçen kurumun belgesi
    # (başında o ad geçen, henüz atanmamış aday) da o eke katılır.
    for a in annexes:
        if not a.entities or not members.get(a.index):
            continue
        for ci, c in enumerate(cands):
            if ci in assigned or _dilekce_engeli(a, c):
                continue
            hit = next((name for name, rx in a.entities if rx.search(c.head or c.folded)), None)
            if hit is None:
                continue
            sc = scores[(a.index, ci)]
            sc.value = max(sc.value, threshold)
            sc.rationale = f"Ekin kapsamında sayılan “{hit}” belgesi; " + sc.rationale[0].lower() + sc.rationale[1:]
            sc.evidence.append(MatchEvidence(field="ek_kapsamı", value=hit, weight=0.0))
            assigned[ci] = a.index
            members[a.index].append(ci)

    # E-posta yazışma zinciri: "yazışma kayıtları", "e-postalar" gibi bir ekin bir e-postası bulunduysa, aynı
    # konulu (RE:/FW: önekleri hariç) henüz atanmamış e-postalar da o eke katılır.
    threads: dict[str, list[int]] = {}
    for ci, c in enumerate(cands):
        k = _thread_key(c)
        if k:
            threads.setdefault(k, []).append(ci)
    for a in annexes:
        if not members.get(a.index):
            continue
        if not _THREAD_CUE.search(fold_text(f"{a.obj.title} {a.obj.evidence_subject} "
                                            + " ".join(r.context for r in a.obj.references))):
            continue
        # yalnız kendi kanıtıyla eşleşmiş üyelerden genişlet: yapay zekânın belirsiz seçimi (scattered) zincire
        # yayılırsa tek hata onlarca sayfaya çoğalıyor
        sure = [ci for ci in members[a.index] if not scores[(a.index, ci)].scattered]
        for k in {_thread_key(cands[ci]) for ci in sure} - {""}:
            for ci in threads.get(k, []):
                if ci in assigned or _dilekce_engeli(a, cands[ci]):
                    continue
                sc = scores[(a.index, ci)]
                sc.value = max(sc.value, threshold)
                sc.rationale = (f"Aynı e-posta yazışmasının parçası (konu: {_subject(cands[ci])[:60]}); "
                                + sc.rationale[0].lower() + sc.rationale[1:])
                sc.evidence.append(MatchEvidence(field="e-posta_zinciri", value=k[:60], weight=0.0))
                assigned[ci] = a.index
                members[a.index].append(ci)

    # Ortadan başlayan "devam dosyaları": başlıksız ve bir bölüm ortasından ("D. ...", küçük harf) açılan dosya,
    # kelime dağarcığı açıkça en çok benzeyen eşleşmiş belgenin devamı sayılır ve onun ekine, hemen arkasına girer.
    follow: dict[int, int] = {}
    for ci, c in enumerate(cands):
        if ci in assigned or c.seg.page_start != 0 or not _starts_mid_document(c):
            continue
        sims = sorted(((_vocab_sim(c, cands[pj]), pj) for pj in assigned), reverse=True)
        if not sims:
            continue
        best_sim, pj = sims[0]
        second = sims[1][0] if len(sims) > 1 else 0.0
        if best_sim >= CONT_MIN_SIM and best_sim - second >= CONT_MARGIN \
                and not _dilekce_engeli(annexes[assigned[pj]], c):
            ai = assigned[pj]
            sc = scores[(ai, ci)]
            sc.value = max(sc.value, threshold)
            sc.rationale = (f"Başlıksız devam dosyası; {cands[pj].doc.original_name} belgesinin devamı "
                            f"(kelime benzerliği %{best_sim * 100:.0f})")
            sc.evidence.append(MatchEvidence(field="devam_dosyası", value=cands[pj].doc.original_name, weight=0.0))
            assigned[ci] = ai
            members[ai].append(ci)
            follow[ci] = pj

    # Kapak + kesit: dilekçe bir rapora sayfa numarasıyla atıf yapıyorsa ("… Rapor, s. 13") ek çoğunlukla
    # raporun kapak sayfası + atıf yapılan sayfadan oluşur. Eşleşen belgesi kapakla başlamayan eke, açıkta
    # kalan ve türü/tarihi çelişmeyen bir kapak sayfası atanır ve alıntı sayfasının ÖNÜNE konur.
    lead: dict[int, int] = {}
    need = [a for a in annexes if members.get(a.index) and _cites_page(a.obj)
            and not any(_is_cover(cands[ci]) for ci in members[a.index])]
    covers = [ci for ci, c in enumerate(cands)
              if ci not in assigned and c.seg.page_count <= 2 and not c.petition_like and _is_cover(c)]
    if need and covers:
        w = [[(scores[(a.index, ci)].value + 1.0) if _cover_fits(a, cands[ci]) else 0.0 for ci in covers]
             for a in need]
        for i, j in _max_assignment(w):
            a, ci = need[i], covers[j]
            target = min(members[a.index], key=lambda x: cands[x].seg.page_start)
            sc = scores[(a.index, ci)]
            sc.value = max(sc.value, threshold)
            sc.rationale = (f"Raporun kapak sayfası: dilekçe bu eke sayfa numarasıyla atıf yapıyor ve eşleşen "
                            f"{cands[target].doc.original_name} kapaksız; kapak, alıntı sayfasının önüne konur")
            sc.evidence.append(MatchEvidence(field="kapak_sayfası", value=cands[target].doc.original_name,
                                             weight=0.0))
            assigned[ci] = a.index
            members[a.index].append(ci)
            lead[ci] = target

    # Dağılmış derleme dosyası: tek bir dosyanın parçaları 3+ farklı eke gittiyse (ör. çok sayfalı bir masraf
    # derlemesi birçok eke dağılır), bu bir bölme/eşleştirme gürültüsüdür; avukat bir dosyayı genellikle tek eke
    # koyar. Dosyanın tamamı, sayfa ağırlıklı toplam puanı en yüksek eke verilir.
    by_doc_all: dict[str, list[int]] = {}
    for ci, c in enumerate(cands):
        by_doc_all.setdefault(c.doc.id, []).append(ci)
    for doc_id, cis in by_doc_all.items():
        got = [ci for ci in cis if ci in assigned]
        if len({annexes[assigned[ci]].number for ci in got}) < SCATTER_MIN_ANNEXES:
            continue
        pages = sum(cands[ci].seg.page_count for ci in cis)
        if pages < SCATTER_MIN_PAGES:
            continue
        # Parçaların her biri kendi ekine içerik kanıtıyla (tutar, tarih, ayırt edici sözcük; yalnız tür/gömme
        # değil) bağlanmışsa bu bir derleme gürültüsü değil, farklı belgelerden oluşan ek paketidir (ör.
        # farklı eklere ait faturalar ve makbuz tek taramada); toplanmaz.
        genuine = {annexes[assigned[ci]].number for ci in got
                   if any(e.weight > 0 and e.field not in _WEAK_FIELDS and e.field not in ("belge_türü",)
                          for e in scores[(assigned[ci], ci)].evidence)
                   and not scores[(assigned[ci], ci)].scattered}
        if len(genuine) >= SCATTER_MIN_ANNEXES:
            continue
        best = max(annexes, key=lambda a: sum(cands[ci].seg.page_count * scores[(a.index, ci)].value for ci in cis))
        if any(_dilekce_engeli(best, cands[ci]) for ci in cis):
            continue
        log.info("Eşleştirme: %s parçaları %d eke dağılmıştı; tamamı EK-%s'e toplandı",
                 cands[cis[0]].doc.original_name, len({assigned[ci] for ci in got}), best.number)
        for ci in cis:
            old = assigned.get(ci)
            if old is not None and ci in members.get(old, []):
                members[old].remove(ci)
                if not members[old]:
                    del members[old]
            assigned[ci] = best.index
            members.setdefault(best.index, []).append(ci)
            sc = scores[(best.index, ci)]
            sc.value = max(sc.value, threshold)
            sc.rationale += "; dosyanın tamamı tek ek olarak alındı (parçaları farklı eklere dağılıyordu), kontrol edin"
            sc.scattered = True

    # Aynı dosyanın bitişik, atanmamış parçaları: en yakın adayı aynı ekse o eke katılır.
    # (Bölme bir ara başlığı yeni belge sanmışsa ekin sayfaları eksik kalmasın.)
    absorbed: set[int] = set()
    merged_seg: dict[int, DocumentSegment] = {}
    by_doc: dict[str, list[int]] = {}
    for ci, c in enumerate(cands):
        by_doc.setdefault(c.doc.id, []).append(ci)

    def best_of(ci: int) -> tuple[Optional[_Annex], float]:
        b = max(annexes, key=lambda a: (scores[(a.index, ci)].value, -a.index), default=None)
        return b, (scores[(b.index, ci)].value if b else 0.0)

    for ci, ai in list(assigned.items()):
        sib = sorted(by_doc[cands[ci].doc.id], key=lambda x: cands[x].seg.page_start)
        pos = sib.index(ci)
        group = [ci]
        for step in (-1, 1):
            j = pos + step
            bridge: list[int] = []   # zayıf ama açık komşular: arkalarında güçlü komşu çıkarsa köprü olarak katılır
            while 0 <= j < len(sib):
                nj = sib[j]
                b, bs = best_of(nj)
                second = max((scores[(a.index, nj)].value for a in annexes if b is not None and a.index != b.index),
                             default=0.0)
                # Komşu parça yalnız bu eke AÇIKÇA yakınsa katılır: zayıf ve başa baş bir "en yakın ek"
                # (yoksa bütün faturalar tek eke toplanabiliyor) birleştirme gerekçesi değildir.
                if nj in assigned or nj in absorbed or b is None or b.index != ai or bs < BRIDGE_MIN \
                        or bs - second < ABSORB_MARGIN:
                    break
                # Gömme sıralaması (+12) "en yakın ek"i değiştirebilir; ama komşu parçada BAŞKA bir ekin sert kural
                # kanıtı (tutar, tarih, esas no …) bu eki aşıyorsa kural tabanlı sıra gömmeyle ezilmez: parça
                # birleştirilmez (sert kanıtlı parça, sert kanıtsız bir ekin %99 "kesin" parçası olmasın).
                if _hard_rival(annexes, scores, ai, nj):
                    break
                # Yalnız belge türü (+ gömme) tutuyorsa komşu ayrı bir belge olabilir (ör. "sevk irsaliyesi ve
                # fatura" ekine komşu sayfadaki başka firmanın emsal faturası toplanabiliyor): kendi içerik kanıtı gerekir.
                # Dosya adı aynı dosyanın bütün parçalarında ortaktır: türü tanınmayan devam parçası için yeter, kendi
                # türü olan parça (Mütalaa dosyasındaki Sözleşme) için parçanın kendi kanıtı sayılmaz.
                shared = ("belge_türü", "dosya_adı") if cands[nj].seg.doc_type else ("belge_türü",)
                if not any(e.weight >= ABSORB_OWN_EVIDENCE and e.field not in _WEAK_FIELDS
                           and e.field not in shared
                           for e in scores[(ai, nj)].evidence):
                    break
                if bs < ABSORB_MIN:
                    # TEST EK-13: 19 sayfalık rapor, tekrar eden üst bilgi yüzünden 1 sayfalık parça (%39) araya
                    # girmişti; ardındaki güçlü parça (%70) varsa köprü olarak aynı eke katılır.
                    bridge.append(nj)
                else:
                    group += bridge + [nj]
                    bridge = []
                j += step
        if len(group) > 1:
            segs = sorted((cands[x].seg for x in group), key=lambda s: s.page_start)
            doc = cands[ci].doc
            base = cands[ci].seg
            ms = DocumentSegment(
                document_id=doc.id, source_file=doc.original_name, page_start=segs[0].page_start,
                page_end=segs[-1].page_end, doc_type=base.doc_type, title=base.title, summary=base.summary,
                language=base.language,
                detected_dates=sorted({d for s in segs for d in s.detected_dates}),
                detected_amounts=list(dict.fromkeys(x for s in segs for x in s.detected_amounts)),
                split_confidence=min(s.split_confidence for s in segs),
                is_virtual=not (segs[0].page_start == 0 and segs[-1].page_end >= doc.page_count - 1),
            )
            ids = {s.id for s in segs}
            idx = next(i for i, s in enumerate(doc.segments) if s.id in ids)
            doc.segments = [s for s in doc.segments if s.id not in ids]
            doc.segments.insert(idx, ms)
            merged_seg[ci] = ms
            absorbed.update(x for x in group if x != ci)
            log.info("Eşleştirme: %s s.%d-%d tek ek olarak birleştirildi", doc.original_name, *ms.page_range)

    # Aynı dosyanın bitişik, başlıksız artık parçaları (K25): avukat bir dosyayı çoğunlukla tek eke koyar; bölücünün
    # eşleşen parçanın hemen yanında bıraktığı, kendi türü olmayan (ya da aynı türden) ve hiçbir eke eşiği geçecek
    # kadar uymayan parçalar belgenin devam sayfalarıdır (gerçek ortamda uzun belgelerin devam sayfaları
    # bölücüde ayrı başlıksız parça olup açıkta kalıyordu). Ana parçaya "devam" olarak bağlanır, gösterilen güven "Kontrol edin"
    # ile sınırlıdır; başka eke uyan, farklı türlü ya da kendi türü çelişen parça katılmaz.
    if threshold <= ELIM_MAX_THRESHOLD:
        sib_of: dict[str, list[int]] = {}
        for ci, c in enumerate(cands):
            sib_of.setdefault(c.doc.id, []).append(ci)
        for sl in sib_of.values():
            sl.sort(key=lambda x: cands[x].seg.page_start)

        def _leftover_ok(ai: int, parent: int, nj: int) -> bool:
            c, p = cands[nj], cands[parent]
            if nj in assigned or (c.seg.doc_type and c.seg.doc_type != p.seg.doc_type):
                return False
            if c.seg.page_start != 0 and c.seg.doc_type == "" and c.seg.page_count > 20:
                return False   # çok uzun başlıksız artık: ayrı bir belge olabilir
            # K26/ORTA-2: bölücü "antet (düzenleyen firma) değişti" diyerek ayırdıysa parça ilgisiz bir not olabilir
            from src.ai_local.document_splitter import _same_issuer
            iss_c, iss_p = _first_page(c).issuer, _first_page(p).issuer
            if iss_c and iss_p and not _same_issuer(iss_c, iss_p):
                return False
            sc = scores[(ai, nj)]
            if sc.conflict or sc.vetoed or any(scores[(b.index, nj)].value >= threshold for b in annexes):
                return False
            # Başka bir eke ait somut kanıtı (tarih, tutar, esas no …) olan parça bağımsız bir belgedir
            # (ör. bir kararın arkasına eklenmiş ayrı belge)
            return not any(e.weight >= LEFTOVER_RIVAL_HARD and e.field.split(" ")[0] in _LEFTOVER_HARD_FIELDS
                           for b in annexes if b.index != ai for e in scores[(b.index, nj)].evidence)

        for ci0 in [x for x in list(assigned) if x not in follow and x not in lead]:
            ai = assigned[ci0]
            if scores[(ai, ci0)].scattered:
                continue
            sib = sib_of[cands[ci0].doc.id]
            pos = sib.index(ci0)
            for step in (1, -1):
                got: list[int] = []
                j = pos + step
                while 0 <= j < len(sib):
                    if sib[j] in absorbed:   # ana parçayla birleştirilmiş bitişik bölüm: üstünden geçilir
                        j += step
                        continue
                    if not _leftover_ok(ai, ci0, sib[j]):
                        break
                    got.append(sib[j])
                    j += step
                prev = ci0
                for nj in got:
                    sc = scores[(ai, nj)]
                    sc.value = max(sc.value, threshold)
                    sc.rationale = (f"Aynı dosyanın bitişik, başlıksız parçası: {cands[ci0].doc.original_name} "
                                    f"dosyasının eşleşen bölümünün devamı sayıldı, kontrol edin")
                    sc.evidence.append(MatchEvidence(field="devam_dosyası", value=cands[ci0].doc.original_name,
                                                     weight=0.0))
                    sc.scattered = True
                    assigned[nj] = ai
                    members.setdefault(ai, []).append(nj)
                    if step == 1:
                        follow[nj] = prev
                        prev = nj
                    else:
                        lead[nj] = ci0
                if step == -1 and got:   # öndekiler sayfa sırasıyla gelsin
                    for nj in got:
                        members[ai].remove(nj)
                    members[ai].extend(reversed(got))

    # sıra: efektif numara grubunda tarih, ad
    by_number: dict[int, list[int]] = {}
    for ci, ai in assigned.items():
        by_number.setdefault(annexes[ai].number, []).append(ci)

    def order_key(ci: int):
        c = cands[ci]
        # Dosya adı "Ek-5 16 Aralık 2011 - 2.pdf" gibi etiket + tarih taşıyorsa avukatın kendi tarihi/sırası esastır
        # (OCR ile okunan içerik tarihleri sıralamayı bozabiliyor); numaralar doğal sırayla (2 < 10) karşılaştırılır.
        fdates = extract_dates(c.doc.original_name) if c.file_annex is not None else []
        name = c.doc.original_name.lower()
        if fdates:
            nat = re.sub(r"\d+", lambda m: m.group().zfill(6), name)
            return (min(fdates), nat, c.seg.page_start)
        return (min(c.dates) if c.dates else date.max, name, c.seg.page_start)

    def ordered(cis: list[int]) -> list[int]:
        """Tarih/ad sırası; kapak sayfaları ait oldukları belgenin önüne, devam dosyaları arkasına."""
        base = sorted((ci for ci in cis if ci not in follow and ci not in lead), key=order_key)
        out: list[int] = []
        for ci in base:
            out += [x for x in cis if lead.get(x) == ci and x not in out]
            out.append(ci)
            chain = ci
            while True:
                nxt = next((x for x in cis if follow.get(x) == chain and x not in out), None)
                if nxt is None:
                    break
                out.append(nxt)
                chain = nxt
        out += [ci for ci in cis if ci not in out]
        return out

    def rival(ai: int, ci: int) -> float:
        """Bu eşleşmeyi tehdit eden en güçlü alternatif: belgenin başka bir eke ya da ekin başka (atanmamış veya
        kendi ekine zayıf bağlı) bir belgeye uyması. Aynı eke giren diğer belgeler rakip değildir."""
        r = max((scores[(b.index, ci)].value for b in annexes if b.number != annexes[ai].number), default=0.0)
        for cj in range(len(cands)):
            if cj == ci or cj in absorbed or (cj in assigned and annexes[assigned[cj]].number == annexes[ai].number):
                continue
            v = scores[(ai, cj)].value
            if cj in assigned and v < scores[(assigned[cj], cj)].value - 5:
                continue  # o belge kendi ekine açıkça daha iyi uyuyor
            r = max(r, v)
        return r

    # İkinci (ve sonraki) belge kuralı: aynı eke birden çok belge girmişse, o ek numarasıyla anılan (dosya adı, belge
    # içeriği, aynı dosyanın parçası) ya da çok-belgeli ek kurallarıyla (çoğul başlık/atıf, tutar toplamı, ek kapsamı,
    # e-posta zinciri, devam dosyası, kapak) giren belgeler muaftır; geri kalanlar arasında en güçlü olan "asıl" belge
    # sayılır (anılan bir belge varsa asıl odur), diğerleri yalnız benzerlikle geldiği için güven tavanına alınır.
    similarity_extra: set[tuple[int, int]] = set()
    rule_fields = {"ek_kapsamı", "e-posta_zinciri", "devam_dosyası", "kapak_sayfası"}
    for ai, cis in members.items():
        cis = [x for x in cis if x in assigned and x not in absorbed]
        if len(cis) < 2 or annexes[ai].plural:
            continue
        a = annexes[ai]
        free_of_rule: list[int] = []
        named_any = False
        for x in cis:
            sx = scores[(ai, x)]
            if x in follow or x in lead or sx.multi_ok or any(e.field in rule_fields for e in sx.evidence):
                named_any = named_any or sx.multi_ok
                continue
            if _second_doc_named(a, cands[x], [cands[y] for y in cis if y != x]):
                named_any = True
                continue
            free_of_rule.append(x)
        if not free_of_rule:
            continue
        if not named_any:
            def strength(x: int):
                sx = scores[(ai, x)]
                return (sx.value, len({e.field.split(" ")[0] for e in sx.evidence
                                       if e.weight > 0 and e.field not in _WEAK_FIELDS}), -cis.index(x))
            free_of_rule.remove(max(free_of_rule, key=strength))
        similarity_extra.update((ai, x) for x in free_of_rule)

    # Yalnız-benzerlik eşleşmesi: dilekçe ek için tarih/tutar veriyor, belgede bunların hiçbiri tutmuyor ve başka somut
    # kanıt (esas no, saat, alıntı, yazar, dosya adı/içerik ek no, ek kapsamı, e-posta zinciri...) da yok.
    hard_fields = {"tutar", "tutar_toplamı", "tarih", "esas_karar_no", "saat", "alıntı_benzerliği", "yazar",
                   "dosya_adı_ek_no", *rule_fields}
    similarity_only: set[tuple[int, int]] = set()
    for ci, ai in assigned.items():
        a, sc, c = annexes[ai], scores[(ai, ci)], cands[ci]
        if not (a.amounts or a.obj.expected_dates) or ci in follow or ci in lead or sc.multi_ok:
            continue
        if any(e.weight >= 0 and e.field.split(" ")[0] in hard_fields for e in sc.evidence):
            continue
        if a.obj.annex_number in _text_annex_nos(c):
            continue
        similarity_only.add((ai, ci))

    matches: list[MatchResult] = []
    owner: dict[str, str] = {}
    match_of: dict[int, MatchResult] = {}
    for number in sorted(by_number):
        for order, ci in enumerate(ordered(by_number[number]), start=1):
            ai = assigned[ci]
            sc, c = scores[(ai, ci)], cands[ci]
            seg = merged_seg.get(ci, c.seg)
            why = sc.rationale
            if ci in merged_seg:
                why += f"; dosyanın bitişik sayfaları da eklendi (s.{seg.page_range[0]}–{seg.page_range[1]})"
            r = rival(ai, ci)
            margin = max(0.0, sc.value - r)
            # Ayrışma payı yalnız somut kanıtla: rakipsiz ama tek/zayıf kanıtlı (yalnız anlamsal benzerlik) bir
            # eşleşme "kesin" sayılmaz. En az iki bağımsız somut kanıtta pay tam verilir.
            solid = len({e.field.split(" ")[0] for e in sc.evidence if e.weight > 0 and e.field not in _WEAK_FIELDS})
            k = min(1.0, max(0, solid - 1) / 1.0)
            conf = round(min(CONF_MAX, sc.value + k * MARGIN_GAIN * min(MARGIN_CAP, margin)), 1)
            # Yakın bir alternatif varken eşleşme "kesin" gösterilemez (ölçümde yüksek puan alan yanlışlar
            # yakın alternatifli eşleşmelerdi): fark < 8 -> en çok "Muhtemel", fark < 3 -> "Kontrol edin".
            if margin < 3 or sc.scattered:
                conf = min(conf, 74.0)
            elif margin < 8:
                conf = min(conf, 85.0)
            if (ai, ci) in similarity_extra:
                # Ürün kuralı: bir eke ikinci belge ancak o ek numarasıyla anılıyorsa kesin sayılır
                conf = min(conf, SECOND_DOC_MAX_CONF)
                why += "; aynı eke ikinci belge: yalnız benzerlik (belge bu ek numarasıyla anılmıyor), kontrol edin"
            elif (ai, ci) in similarity_only and conf > SIMILARITY_ONLY_MAX_CONF:
                # Dilekçe bu ek için tarih/tutar veriyor ama belgede hiçbiri tutmuyor, ek numarası da anılmıyor:
                # yalnız tür/ifade benzerliğiyle gelen eşleşme "kesin" sayılmaz (belgesi klasörde olmayan eke tuzak belge)
                conf = SIMILARITY_ONLY_MAX_CONF
                why += "; dilekçedeki tarih/tutar belgede bulunamadı, yalnız tür/ifade benzerliği: kontrol edin"
            elif margin >= 25 and k:
                why += f"; klasörde bu eke uyan başka güçlü belge yok (en yakın alternatif %{r:.0f})"
            elif margin < 8:
                why += f"; DİKKAT: yakın bir alternatif var (%{r:.0f}), kontrol edin"
            m = MatchResult(annex_number=number, document_id=c.doc.id, segment_id=seg.id,
                            confidence=conf, rationale=why, evidence=sc.evidence,
                            order_in_annex=order, translate=seg.needs_translation)
            matches.append(m)
            owner[m.id] = annexes[ai].obj.id
            match_of[ci] = m
    for ci, parent in list(follow.items()) + list(lead.items()):
        if ci in match_of and parent in match_of:
            match_of[ci].part_of = match_of[parent].id

    # Açıkta kalanlar: hiçbir parçası eşleşmeyen dosya tek satır (tüm sayfalar) olarak gösterilir.
    unmatched: list[UnmatchedDocument] = []
    for doc_id, cis in by_doc.items():
        free = [ci for ci in sorted(cis, key=lambda x: cands[x].seg.page_start)
                if ci not in assigned and ci not in absorbed]
        if not free:
            continue
        doc = cands[free[0]].doc
        whole = len(free) == len(cis)
        rows = [free] if whole else [[ci] for ci in free]
        for grp in rows:
            bests = [best_of(ci) for ci in grp]
            best, bscore = max(bests, key=lambda t: t[1]) if bests else (None, 0.0)
            seg = cands[grp[0]].seg
            unmatched.append(UnmatchedDocument(
                document_id=doc.id, segment_id=None if whole else seg.id, filename=doc.original_name,
                page_range=(1, max(doc.page_count, 1)) if whole else seg.page_range,
                best_candidate_annex=best.number if best and bscore > 0 else None,
                best_candidate_score=bscore if best else 0.0))

    unmatched_annexes: list[int] = []
    for a in annexes:
        if a.index not in members and a.number not in unmatched_annexes:
            unmatched_annexes.append(a.number)

    report = MatchingReport(matches=matches, unmatched_documents=unmatched,
                            unmatched_annexes=unmatched_annexes, threshold=threshold)
    return report, owner


def match_annexes(analysis: PetitionAnalysis, docs: list[ClientDocument], threshold: float = 60.0,
                  use_llm: bool = True, numbering: Optional[dict[str, int]] = None) -> MatchingReport:
    """Dilekçe eklerini belge segmentleriyle eşleştirir. Segmenti olmayan sayfa taşıyan belgeler için
    önce sezgisel bölme yapılıp ``doc.segments`` doldurulur."""
    return match_annexes_with_ids(analysis, docs, threshold, use_llm, numbering)[0]


# ----------------------------------------------------------------------------------------------------------------
# Arka planda yapay zekâ ile boş ek doldurma (10-11.11.2026 ölçümü: LLM adımları geliştirme kümesinde +16 sayfa,
# süreyi ~3 katına çıkarıyordu; kazanç hep "kuralın boş bıraktığı eki" bulmaktan geliyordu).
#
# Akış: önce yapay zekâsız (kural + gömme) eşleştirme sonucu kullanıcıya hemen gösterilir; ardından bu işlev arka
# planda, aynı girdiyle YAPAY ZEKÂLI eşleştirmeyi çalıştırır ve yalnız kural sonucunda BOŞ kalan eklere bulduğu
# belgeleri öneri olarak döndürür. Kural sonucundaki hiçbir eşleşme değiştirilmez ya da silinmez. Güven "Kontrol
# edin" bandında (<75) sınırlıdır; böylece "Kesin" ama yanlış eşleşme üretilemez.
# ----------------------------------------------------------------------------------------------------------------
FILL_MAX_CONF = 74.0
FILL_NOTE = "; kural boş bıraktı, yerel yapay zekâ arka planda buldu — kontrol edin"


@dataclass
class LLMFill:
    """Boş bir eke önerilen belge/parça. Sayfa indeksleri 0 tabanlı ve kapsayıcıdır (proje sözleşmesi)."""
    annex_number: int
    document_id: str
    page_start: int
    page_end: int
    confidence: float
    rationale: str
    evidence: list[MatchEvidence]
    order_in_annex: int = 1


def _taken_pages(report: MatchingReport, docs: list[ClientDocument]) -> dict[str, set[int]]:
    """Kural sonucunda bir eke bağlı sayfalar: {belge kimliği: {sayfa indeksi}}."""
    by_doc = {d.id: d for d in docs}
    taken: dict[str, set[int]] = {}
    for m in report.matches:
        d = by_doc.get(m.document_id)
        if d is None:
            continue
        seg = next((s for s in d.segments if s.id == m.segment_id), None) if m.segment_id else None
        a, b = (seg.page_start, seg.page_end) if seg else (0, max(d.page_count, 1) - 1)
        taken.setdefault(d.id, set()).update(range(a, b + 1))
    return taken


def llm_fill_empty_annexes(analysis: PetitionAnalysis, docs: list[ClientDocument], report: MatchingReport,
                           threshold: float = 60.0, numbering: Optional[dict[str, int]] = None
                           ) -> list[LLMFill]:
    """Yapay zekâlı eşleştirmeyi çalıştırıp yalnız ``report`` (kural sonucu) içinde boş kalan eklere bulunanları döndürür.

    ``docs`` ve ``analysis`` bu çağrıda DEĞİŞTİRİLEBİLİR (eşleştirici bitişik parçaları birleştirir): çağıran, canlı
    verinin bir kopyasını (``copy.deepcopy``) vermelidir. Ollama yoksa ya da boş ek yoksa boş liste döner.
    """
    empty = set(report.unmatched_annexes)
    if not empty or not docs:
        return []
    try:
        if not ollama_client.is_available():
            return []
    except Exception:  # noqa: BLE001
        return []
    taken = _taken_pages(report, docs)
    full, _ = match_annexes_with_ids(analysis, docs, threshold, True, numbering)
    by_doc = {d.id: d for d in docs}
    fills: list[LLMFill] = []
    for m in sorted(full.matches, key=lambda x: (x.annex_number, x.order_in_annex)):
        if m.annex_number not in empty:
            continue
        d = by_doc.get(m.document_id)
        if d is None:
            continue
        seg = next((s for s in d.segments if s.id == m.segment_id), None) if m.segment_id else None
        a, b = (seg.page_start, seg.page_end) if seg else (0, max(d.page_count, 1) - 1)
        if taken.get(d.id, set()) & set(range(a, b + 1)):
            continue   # kural sonucunda bir eke bağlı sayfalar yerinde kalır
        fills.append(LLMFill(
            annex_number=m.annex_number, document_id=d.id, page_start=a, page_end=b,
            confidence=min(m.confidence, FILL_MAX_CONF), rationale=m.rationale + FILL_NOTE,
            evidence=list(m.evidence), order_in_annex=m.order_in_annex))
        taken.setdefault(d.id, set()).update(range(a, b + 1))
    log.info("Arka plan yapay zekâ: %d boş ekten %d ek için %d belge önerildi",
             len(empty), len({f.annex_number for f in fills}), len(fills))
    return fills
