"""Alt belge adlarını yerel yapay zekâyla zenginleştirme.

Amaç: kural tabanlı ad ("15.01.2025 tarihli Fatura") yerine
"Akdal Denizcilik – Nordan Shipping 15.01.2025 tarihli FT250101-07 no'lu Nihai Fatura" gibi
TÜR + TARAF(LAR) + TARİH + NUMARA biçiminde ad üretmek.

İş bölümü:
    * Tarih ve belge numarası **koddan** gelir (regex; OCR hatalarına toleranslı).
    * Yerel modelden **yalnızca** taraf(lar) ve kısa konu istenir (``ollama_client`` üzerinden, JSON).

Uydurma koruması (grounding): modelin döndürdüğü her taraf/konu sözcüğü belge metninde
(``fold_text`` ile, Türkçe duyarlı) geçmek zorundadır. Geçmeyen sözcük içeren yanıtın **tamamı**
atılır ve kural tabanlı ad aynen döner. Jenerik ad ("Belge", "Metin", "Dosya") üretilmez.

Süre bütçesi: belge başına en çok 1 model çağrısı, çağrı başına ≤ 5 sn (kısa istem: ilk ~1500
karakter). Ollama yoksa / zaman aşımı olursa / yanıt bozuksa kural tabanlı ad döner — adlandırma
hiçbir zaman modele bağımlı değildir.
"""

from __future__ import annotations

import functools
import logging
import re
import time
from datetime import date
from typing import Any, Iterable, Optional

from src.ai_local import ollama_client
from src.gunluk_maske import gizli_hata
from src.ai_local.document_splitter import extract_dates, fold_text
from src.parsers.petition_analyzer import normalize_text, tr_lower

log = logging.getLogger(__name__)

# D15 — zaman aşımı ve toplam bütçe donanıma göre: ekran kartı sınıfında (>= 6 GB) model hızlı
# yanıtlar (5 sn / 60 sn); işlemcide aynı model yavaştır (20 sn / 180 sn). Donanım okunamazsa
# güvenli taraf seçilir: işlemci varsayımı.
LLM_TIMEOUT_GPU = 5.0      # ekran kartı sınıfı: çağrı başına üst sınır
LLM_TIMEOUT_CPU = 20.0     # işlemci sınıfı: çağrı başına üst sınır
ENRICH_BUDGET_GPU = 60.0   # ekran kartı sınıfı: toplu adlandırma toplam bütçesi
ENRICH_BUDGET_CPU = 180.0  # işlemci sınıfı: toplu adlandırma toplam bütçesi
LLM_HEAD_CHARS = 1500      # modele gönderilen metin (kısa istem -> hızlı yanıt)
RULE_HEAD_CHARS = 2000     # kural tabanlı numara/tarih araması yalnız belgenin başında
MAX_NAME_LEN = 110         # üretilen adın üst sınırı (arayüz sütununa sığsın)
MAX_PARTIES = 2            # en çok 2 taraf (düzenleyen + alıcı)

@functools.lru_cache(maxsize=1)
def _donanim_ekran_karti() -> bool:
    """Donanım ekran kartı sınıfında mı (>= 6 GB kart)? Okunamazsa ``False`` (işlemci varsayımı).

    D19 — donanım sorgusu (nvidia-smi / WMI) pahalıdır: sonuç süreç başına BİR kez ölçülür ve
    ``functools.lru_cache`` ile saklanır. Testler ``_d15_onbellegi_temizle()`` ile sıfırlar.
    """
    try:
        from src import sysinfo

        return bool(sysinfo.is_gpu_class(sysinfo.hardware_profile()))
    except Exception as exc:  # noqa: BLE001 — donanım bilgisi adlandırmayı durdurmamalı
        log.info("Alt belge adı: donanım bilgisi okunamadı, işlemci varsayımı (%s)", exc)
        return False


def varsayilan_zaman_asimi(gpu: Optional[bool] = None) -> float:
    """Çağrı başına zaman aşımı (sn): ekran kartı sınıfı 5, işlemci 20 (D15)."""
    if gpu is None:
        gpu = _donanim_ekran_karti()
    return LLM_TIMEOUT_GPU if gpu else LLM_TIMEOUT_CPU


def varsayilan_butce(gpu: Optional[bool] = None) -> float:
    """Toplu adlandırma toplam bütçesi (sn): ekran kartı sınıfı 60, işlemci 180 (D15)."""
    if gpu is None:
        gpu = _donanim_ekran_karti()
    return ENRICH_BUDGET_GPU if gpu else ENRICH_BUDGET_CPU


# D19 — çağrı zaman aşımı ve toplam bütçe import anında DEĞİL, ilk kullanımda hesaplanır ve
# önbelleğe alınır: modülün içe aktarılması donanım sorgusu (nvidia-smi/WMI) çalıştırmaz.
# ``LLM_TIMEOUT`` / ``ENRICH_BUDGET`` modül öznitelikleri modül düzeyindeki ``__getattr__`` ile
# tembel üretilir; testler/çağıranlar bu adlara değer atayarak davranışı geçersiz kılmaya devam eder.
_D15_ONBELLEK: dict[str, float] = {}

_D15_URETICILER = {
    "LLM_TIMEOUT": varsayilan_zaman_asimi,
    "ENRICH_BUDGET": varsayilan_butce,
}


def _d15_deger(ad: str) -> float:
    """``LLM_TIMEOUT``/``ENRICH_BUDGET``: elle atanmış değer varsa o, yoksa ilk kullanımda hesaplanır (önbellekli)."""
    deger = globals().get(ad)
    if deger is not None:
        return float(deger)
    if ad not in _D15_ONBELLEK:
        _D15_ONBELLEK[ad] = _D15_URETICILER[ad]()
    return _D15_ONBELLEK[ad]


def _d15_onbellegi_temizle() -> None:
    """Donanım sınıfı önbelleğini ve türetilen zaman aşımı/bütçe değerlerini sıfırlar."""
    _D15_ONBELLEK.clear()
    _donanim_ekran_karti.cache_clear()
    for ad in _D15_URETICILER:
        globals().pop(ad, None)


def __getattr__(ad: str) -> float:
    """Modül özniteliği tembel erişimi (PEP 562): yalnız D15 sabitleri için."""
    if ad in _D15_URETICILER:
        return _d15_deger(ad)
    raise AttributeError(f"module {__name__!r} has no attribute {ad!r}")

# --------------------------------------------------------------------------- #
# Türkçe / metin yardımcıları
# --------------------------------------------------------------------------- #

_TR_LETTERS = "a-z0-9çğıöşü"


def _lo(s: str) -> str:
    """Uzunluğu koruyan Türkçe küçük harf: eşleşme konumları normalize edilmiş metinle hizalı kalır."""
    return tr_lower(normalize_text(s or ""))


# --------------------------------------------------------------------------- #
# Belge numarası (kural tabanlı, OCR toleranslı)
# --------------------------------------------------------------------------- #

# Sık OCR karışmaları: o/0, ı/i/1, s/ş, c/ç, g/ğ, u/ü
_OCR_CLASSES = {
    "o": "[o0]", "i": "[iı1]", "ı": "[iı1]", "s": "[sş]", "ş": "[sş]",
    "c": "[cç]", "ç": "[cç]", "g": "[gğ]", "ğ": "[gğ]", "u": "[uü]", "ü": "[uü]",
}

# Etiketler küçük harfle yazılır; _tolerant() OCR sınıflarına çevirir (ör. "sayı" -> "say[iı1]").
_LABEL_BASES = (
    "fatura numarasi", "fatura numarası", "invoice number", "bill of lading no",
    "konsimento numarasi", "konşimento numarasi",
    "fatura no", "fatura nr", "invoice no", "invoice nr", "esas no", "esas numarasi", "esas numarası",
    "belge no", "makbuz no", "dekont no", "seri no", "konsimento no", "konşimento no",
    "b/l no", "bl no", "sayı", "sayi", "no", "nr",
)


def _tolerant(word: str) -> str:
    return "".join(_OCR_CLASSES.get(ch) or re.escape(ch) for ch in word)


def _label_alternation() -> str:
    """Uzun etiketler önce denenir ('fatura no' > 'no'); küme tekilleştirilir."""
    pats = {_tolerant(w.lower()) for w in _LABEL_BASES}
    return "|".join(sorted(pats, key=len, reverse=True))


# Etiketten sonra harf gelmemeli ("Sayın" -> "sayı"+n eşleşmesin), ardından isteğe bağlı ayırıcı.
_LABEL_RX = re.compile(
    r"(?<![" + _TR_LETTERS + r"])(" + _label_alternation() + r")(?![" + _TR_LETTERS + r"])"
    r"[ \t]*[:.\-=;]{0,2}[ \t]*"
)

_VALUE_CHARS = "A-Za-zÇĞİÖŞÜçğıöşü0-9"
_VAL_RX = re.compile(r"([" + _VALUE_CHARS + r"][" + _VALUE_CHARS + r"./_\-]{1,29})")
_DATE_ONLY_RX = re.compile(r"^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}$")
# D15: tek başına yıl ("Sayı: 2010" -> "2010 no'lu" hatası) ve tarih parçası ("12.04")
# belge numarası SAYILMAZ. "2026/87", "2026/1234" gibi yıl + sıra numarası biçimleri numaradır
# (esas/defter numarası olarak yaygın), bu yüzden yıl-ay kuralı bilerek YOK.
_YEAR_ONLY_RX = re.compile(r"^(?:19|20)\d{2}$")
_DATE_FRAGMENT_RX = re.compile(r"^(?:0?[1-9]|[12]\d|3[01])[./-](?:0?[1-9]|1[0-2])$")


def _clean_number(value: str) -> str:
    """Aday değeri doğrular: en az bir rakam içermeli, tarih/yıl olmamalı, kenar noktalama atılır."""
    v = (value or "").strip(" .,:/_-–—|()")
    if len(v) < 2 or not any(ch.isdigit() for ch in v):
        return ""
    if _DATE_ONLY_RX.match(v):
        return ""    # "Sayı: 12.04.2024" bir belge numarası değil
    if _YEAR_ONLY_RX.match(v):
        return ""    # "Sayı: 2010" bir yıl; numara değil
    if _DATE_FRAGMENT_RX.match(v):
        return ""    # "12.04", "2024/06" tarih parçası
    return v


def _number_candidates(text: str) -> list[tuple[int, int, str]]:
    """[(satır no, konum, değer)] — belgenin başındaki tüm numara adayları."""
    norm = normalize_text(text or "")
    lo = _lo(norm)    # uzunluk korunur -> m.end() ile norm üzerinden değer okunabilir
    out: list[tuple[int, int, str]] = []
    for m in _LABEL_RX.finditer(lo):
        vm = _VAL_RX.match(norm, m.end())
        if not vm:
            continue
        value = _clean_number(vm.group(1))
        if value:
            out.append((lo.count("\n", 0, m.start()), m.start(), value))
    return out


def extract_doc_number(text: str, head_chars: int = RULE_HEAD_CHARS) -> str:
    """Belge numarası ("Fatura No", "Sayı", "Esas No", "B/L No", "No:" …; ilk satırlardaki aday kazanır)."""
    cands = _number_candidates(normalize_text(text or "")[:head_chars])
    if not cands:
        return ""
    return min(cands, key=lambda c: (c[0], c[1]))[2]


# --------------------------------------------------------------------------- #
# Tarih (kural tabanlı)
# --------------------------------------------------------------------------- #

_D_NUM = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?!\d)")
_D_ISO = re.compile(r"(?<!\d)(\d{4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)")


def _year(y: str) -> int:
    n = int(y)
    if len(y) <= 2:      # OCR/el yazısı: "26.06.26"
        return 2000 + n if n < 70 else 1900 + n
    return n


def extract_doc_date(text: str, head_chars: int = RULE_HEAD_CHARS) -> Optional[date]:
    """Metnin başında ilk geçen tarih (künye satırındaki tarih); yoksa ay adlı biçimlerden en yenisi."""
    head = normalize_text(text or "")[:head_chars]
    m = _D_NUM.search(head)
    if m:
        try:
            return date(_year(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    m = _D_ISO.search(head)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    dates = extract_dates(head)
    return max(dates) if dates else None


def format_date(value: Optional[date]) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


# --------------------------------------------------------------------------- #
# Yerel model: yalnız taraf(lar) + konu
# --------------------------------------------------------------------------- #

_LLM_SYSTEM = ("Yalnızca verilen belge metninden bilgi çıkarırsın. Metinde geçmeyen hiçbir sözcük yazmazsın.")


def _llm_prompt(head: str) -> str:
    return (
        "Aşağıdaki belge metninden yalnız iki alanı çıkar.\n"
        "taraflar: belgede adı geçen en çok 2 taraf (düzenleyen ve alıcı kurum/kişi), METİNDEKİ yazımıyla.\n"
        "konu: belgenin konusu, en çok 4 sözcük, yine metindeki sözcüklerle.\n"
        "Metinde geçmeyen sözcük yazma; emin değilsen boş liste / boş metin döndür.\n"
        'Yanıt yalnızca JSON: {"taraflar": ["..."], "konu": "..."}\n\n'
        f"METİN:\n{head}"
    )


# Zaman aşımı tanıma: ollama_client, requests'in zaman aşımını OllamaUnavailableError'a sarar
# (``raise ... from exc``); alt nedeni sınıf adıyla tanırız (requests içe aktarmadan).
_ZAMAN_ASIMI_TURLERI = frozenset({"Timeout", "ReadTimeout", "ConnectTimeout", "TimeoutError"})


def _zaman_asimi_mi(exc: BaseException) -> bool:
    """İstisna bir zaman aşımından mı kaynaklanıyor? (Ollama çağrısı yanıt vermedi)"""
    neden: Optional[BaseException] = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
    while neden is not None:
        if isinstance(neden, TimeoutError) or type(neden).__name__ in _ZAMAN_ASIMI_TURLERI:
            return True
        neden = getattr(neden, "__cause__", None) or getattr(neden, "__context__", None)
    if isinstance(exc, TimeoutError):
        return True
    metin = str(exc).lower()
    return "timeout" in metin or "timed out" in metin or "zaman aşımı" in metin


def _ask_model(head: str, durum: Optional[dict] = None) -> Optional[dict]:
    """Tek çağrı (belge başına 1). Hata/boş/bozuk yanıt -> None (kural tabanlı ada düşülür).

    ``durum`` verilirse zaman aşımı olduğunda ``durum["zaman_asimi"] = True`` yazılır (toplu
    adlandırmanın raporu için); çağrı davranışı değişmez.
    """
    try:
        data = ollama_client.generate_json(_llm_prompt(head), model=ollama_client.ANALYSIS_MODEL,
                                          system=_LLM_SYSTEM, timeout=_d15_deger("LLM_TIMEOUT"))
    except (ollama_client.OllamaUnavailableError, ValueError, TypeError) as exc:
        if durum is not None and _zaman_asimi_mi(exc):
            durum["zaman_asimi"] = True
        log.info("Alt belge adı: model çağrısı atlandı (%s)", gizli_hata(exc))
        return None
    except Exception as exc:  # noqa: BLE001 — adlandırma hiçbir zaman akışı durdurmamalı
        log.warning("Alt belge adı: beklenmeyen model hatası (%s)", gizli_hata(exc))
        return None
    return data if isinstance(data, dict) else None


_GENERIC = {"belge", "metin", "dosya", "evrak", "document", "file", "text", "adi", "ad", "belge adi"}


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for x in value:
        s = re.sub(r"\s+", " ", str(x)).strip(" .,:;-–—|()")
        if s:
            out.append(s)
    return out


def _is_generic(value: str) -> bool:
    """'Belge', 'Metin', 'Dosya' gibi hiçbir şey anlatmayan öneriler kabul edilmez."""
    words = re.findall(r"[0-9a-z]+", fold_text(value))
    return not words or all(w in _GENERIC for w in words)


def _grounded(value: str, doc_fold: str) -> bool:
    """Önerinin her anlamlı sözcüğü belge metninde geçiyor mu? (1-2 harfli kısaltmalar yok sayılır)"""
    words = [w for w in re.findall(r"[0-9a-z]+", fold_text(value)) if len(w) >= 3]
    if not words:
        return False
    return all(w in doc_fold for w in words)


def _suggestions(data: Optional[dict], doc_fold: str) -> Optional[tuple[list[str], str]]:
    """Model yanıtını doğrular. Uydurma/jenerik öneri varsa None: zenginleştirme tamamen atılır."""
    if not data:
        return None
    parties = _as_list(data.get("taraflar") or data.get("parties"))[:MAX_PARTIES]
    parties = [p[:60] for p in parties]
    konu = " ".join(_as_list(data.get("konu") or data.get("subject")))[:80].strip()
    if not parties and not konu:
        return None
    for s in parties + ([konu] if konu else []):
        if not _grounded(s, doc_fold) or _is_generic(s):
            # Gizlilik: önerinin kendisi (taraf adı/konu) günlüğe yazılmaz, yalnız uzunluğu
            log.info("Alt belge adı: uydurma/jenerik öneri atıldı (%d karakter)", len(s))
            return None
    return parties, konu


# --------------------------------------------------------------------------- #
# Birleştirme
# --------------------------------------------------------------------------- #


def _join(*parts: str) -> str:
    return " ".join(p for p in parts if p)


def _tidy(s: str) -> str:
    s = re.sub(r"\s+", " ", (s or "").strip(" .,:;-–—|()"))
    if s and s == s.lower():    # model küçük harfle döndürdüyse ilk harfi büyüt
        s = s[:1].upper() + s[1:]
    return s


def _type_part(konu: str, doc_type: str) -> str:
    """Tür bölümü: konu + tür ("Nihai Fatura"); konu türü zaten içeriyorsa konu yeter."""
    k = _tidy(konu)
    dtype = (doc_type or "").strip()
    if k and dtype:
        return k if fold_text(dtype) in fold_text(k) else f"{k} {dtype}"
    return k or dtype


def _clip(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit].rstrip(" .,:;-–—|()")


def _fit(name: str, limit: int = MAX_NAME_LEN) -> str:
    if len(name) <= limit:
        return name
    cut = name[:limit]
    sp = cut.rfind(" ")
    if sp >= limit // 2:
        cut = cut[:sp]
    return cut.rstrip(" .,:;-–—|()")


def _build(parties: list[str], when: Optional[date], number: str, konu: str, doc_type: str) -> str:
    """Sıralama: taraf(lar) + tarih + numara + tür. Uzunsa önce konu, sonra ikinci taraf düşer."""
    when_s = f"{format_date(when)} tarihli" if when else ""
    num_s = f"{number} no'lu" if number else ""
    tp = _type_part(konu, doc_type)
    dtype = (doc_type or "").strip()

    name = _join(" – ".join(parties), when_s, num_s, tp)
    if len(name) <= MAX_NAME_LEN:
        return name
    if konu and tp == dtype:      # konu yoktu, tür zaten tek parça
        return _fit(name)
    if konu and dtype:            # konuyu at, tür kalsın
        name = _join(" – ".join(parties), when_s, num_s, dtype)
        if len(name) <= MAX_NAME_LEN:
            return name
    if len(parties) > 1:          # tek taraf yeter
        name = _join(parties[0], when_s, num_s, dtype or tp)
        if len(name) <= MAX_NAME_LEN:
            return name
    if parties:                   # taraf adını kısalt
        name = _join(_clip(parties[0], 30), when_s, num_s, dtype or tp)
        if len(name) <= MAX_NAME_LEN:
            return name
    return _fit(name)


# --------------------------------------------------------------------------- #
# Genel API
# --------------------------------------------------------------------------- #


def enrich_name(doc_type: str, text: str, rule_name: str, date: Optional[date] = None,
                use_llm: bool = True, durum: Optional[dict] = None) -> str:
    """Alt belge adını zenginleştirir: taraf(lar) + tarih + numara + tür.

    ``rule_name`` kural tabanlı ad (yedek: model yoksa/hatalıysa/uyduramadıysa aynen döner).
    ``date`` verilirse kullanılır; verilmezse metinden çıkarılır. Numara her zaman koddan gelir.
    ``durum`` isteğe bağlı sözlük: zaman aşımı bilgisini çağırana taşır (``_ask_model``).
    """
    rule_name = (rule_name or "").strip()
    if not use_llm:
        return rule_name

    norm = normalize_text(text or "")
    head = norm[:LLM_HEAD_CHARS].strip()
    if not head:
        return rule_name

    data = _ask_model(head, durum)
    found = _suggestions(data, fold_text(norm[:RULE_HEAD_CHARS]))
    if found is None:
        return rule_name
    parties, konu = found
    doc_type = (doc_type or "").strip()
    if not doc_type and not konu:      # tür de konu da yoksa ad kurulamaz (jenerik ad üretilmez)
        return rule_name

    name = _build(parties, date or extract_doc_date(norm), extract_doc_number(norm), konu, doc_type)
    if not name or _is_generic(name.replace(" – ", " ")):
        return rule_name
    return name


def _item_fields(item: Any) -> dict:
    """Toplu girdi: {"doc_type","text","rule_name","date"} sözlüğü ya da (doc_type, text, rule_name, date)."""
    if isinstance(item, dict):
        d = item.get("date")
        return {"doc_type": str(item.get("doc_type") or ""), "text": str(item.get("text") or ""),
                "rule_name": str(item.get("rule_name") or ""), "date": d if isinstance(d, date) else None}
    if isinstance(item, (list, tuple)):
        vals = list(item) + [None] * (4 - len(item))
        d = vals[3]
        return {"doc_type": str(vals[0] or ""), "text": str(vals[1] or ""),
                "rule_name": str(vals[2] or ""), "date": d if isinstance(d, date) else None}
    raise TypeError("Toplu adlandırma öğesi sözlük ya da (doc_type, text, rule_name, date) demeti olmalı")


def enrich_many(items: Iterable[Any], budget_seconds: Optional[float] = None,
                use_llm: bool = True) -> list[str]:
    """Toplu adlandırma; toplam süre bütçesi dolunca kalanlara kural tabanlı ad verilir.

    ``budget_seconds`` verilmezse donanıma göre varsayılan kullanılır (``ENRICH_BUDGET``:
    işlemcide 180 sn, ekran kartı sınıfında 60 sn).
    Bütçe, bir sonraki çağrının (≤ ``LLM_TIMEOUT``) bütçeyi aşmaması gözetilerek kontrol edilir.
    Girdi sırası korunur; dönen liste ``enrich_name`` sonuçlarıdır (model yoksa ``rule_name``).

    Zaman aşımı: art arda 2 çağrı zaman aşımına uğrarsa model yanıt vermiyor sayılır ve kalan
    belgeler için model ÇAĞRILMAZ (kural tabanlı ad verilir). İş sonunda zaman aşımı sayısı TEK
    ``log.warning`` ile raporlanır.

    Ollama'ya bağlanılamıyorsa (``ollama_client.erisilemiyor``) kalan belgelerde model çağrılmaz; tek satır yazılır.
    """
    if budget_seconds is None:
        budget_seconds = _d15_deger("ENRICH_BUDGET")
    started = time.perf_counter()
    out: list[str] = []
    zaman_asimi = 0
    ardisik = 0
    model_durduruldu = False
    durdurulan = 0
    erisimsiz = 0
    for item in items:
        f = _item_fields(item)
        left = budget_seconds - (time.perf_counter() - started)
        if use_llm and ollama_client.erisilemiyor():
            erisimsiz += 1
            out.append(f["rule_name"])
            continue
        if model_durduruldu:
            durdurulan += 1
            out.append(f["rule_name"])
            continue
        if not use_llm or left < _d15_deger("LLM_TIMEOUT"):
            out.append(f["rule_name"])
            continue
        durum: dict = {}
        out.append(enrich_name(f["doc_type"], f["text"], f["rule_name"], f["date"], use_llm=True, durum=durum))
        if ollama_client.erisilemiyor():      # bağlantı bu çağrıda reddedildi: zaman aşımı sayılmaz
            erisimsiz += 1
            continue
        if durum.get("zaman_asimi"):
            zaman_asimi += 1
            ardisik += 1
            if ardisik >= 2:            # model yanıt vermiyor; kalanlarda boşuna beklemeyelim
                model_durduruldu = True
        else:
            ardisik = 0
    if zaman_asimi:
        ek = (f"{durdurulan} belge model çağrılmadan kural tabanlı adlandırıldı." if durdurulan
              else "kural tabanlı adlara düşüldü.")
        log.warning("Alt belge adı: %d model çağrısı zaman aşımına uğradı; %s", zaman_asimi, ek)
    if erisimsiz:
        log.warning("Alt belge adı: Ollama'ya erişilemiyor; %d belge kural tabanlı adlandırıldı.", erisimsiz)
    return out
