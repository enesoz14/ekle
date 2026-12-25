"""P4 (S28): yabancı / tahkim ek etiketi aileleri.

Dilekçede "Exhibit C-1", "Exhibit R-1", "C-1"/"R-1" (yalnız tahkim bağlamında), "CLA-1"/"RLA-1", "Annex 1", "Appendix A",
"Schedule 1", "Attachment 1", "Enclosure 1" gibi etiketler birer AYRI numara ailesidir: aileler birbirine karışmaz,
tutarlılık denetimi (mükerrer / atlama / sıra) aile başına yapılır, aileler arasında ve aile içinde NUMARA DÜZELTME
ÖNERİSİ üretilmez (yalnız bilgi uyarısı). Harfli etiketlerde ("Appendix A") sıra denetimi için A=1, B=2 ….
Roma rakamlı etiketler ("Annex II", "Exhibit III") ayrı bir aile ("annex-roma") olur: sıra/atlama denetimi için tamsayı
(I..XXXIX), kullanıcıya/dosya adına/damgaya yazıldığı gibi Roma rakamı gider. Roma rakamı yalnız ailenin sözcüğüne (Annex,
Exhibit, Appendix …) BİTİŞİK yazılabilir ("Part II", "Section IV", "World War II", "II. Hukuki Değerlendirme" ek değildir).

Bu modül yalnız METİN TARAMASI yapar (``gruplar``) ve ailelerin sıra/atlama/mükerrer denetimini yürütür
(``aile_sorunlari``). Ek nesnelerinin kurulması ``petition_analyzer`` içindedir. Modül ağ/dosya/LLM kullanmaz; günlüğe
metin yazmaz.

Karar ilkesi (Türkçe dilekçede yanlış pozitif olmasın):
* Sözcük önekli biçimler ("Exhibit C-1", "Annex 2", "Appendix A") ve ayırt edici kodlar ("CLA-3") KURAL yolunda ek sayılır.
* Çıplak "C-1"/"R-1" yalnız tahkim bağlamı varsa (belgede Exhibit/Claimant/Respondent/Tribunal …) ya da parantez içinde
  tek başına etiket olup aynı kodun en az iki farklı numarası bu biçimde geçiyorsa ve belge Türkçe değilse kural yoludur;
  aksi hâlde ADAY (soru) olur. "R-1 sınıfı", "C-1 blok", plaka, ada/parsel gibi birim bağlamları hiç etiket sayılmaz.
* Başka belgenin ekine işaret edenler ("Schedule 3 to the Agreement", "Exhibit C-12 to the Statement of Claim", "the
  Contract's Annex 2") ya da küçük harfle yazılmış sayısal biçimler ("see annex 1") ADAY olur (soru); otomatik ek sayılmaz.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from src.models.schemas import ConsistencyIssue, ConsistencyIssueType, EtiketAilesi

#: Aile anahtarı öneki: ``_RefInfo.family`` değeri "L:<anahtar>" olur (EK ailesi "e", Delil ailesi "d").
ONEK = "L:"

_L = "A-Za-zÇĞİÖŞÜçğıöşü"

# Roma rakamı I..XXXIX (yalnız BÜYÜK harf; "Annex Id", "Annex IIx" gibi sözcük devamı tarayıcıdaki ``(?![\w])`` ile elenir)
_ROMA_RE = r"(?=[IVX])X{0,3}(?:IX|IV|V?I{0,3})"
_ROMA_DEGER = {"I": 1, "V": 5, "X": 10}


def roma_say(tok: str) -> Optional[int]:
    """"IV" -> 4 (1..39); geçersiz / canonical olmayan yazım ("IIII", "VX") için None."""
    if not tok or not re.fullmatch(_ROMA_RE, tok):
        return None
    toplam = 0
    for i, ch in enumerate(tok):
        v = _ROMA_DEGER[ch]
        toplam += -v if i + 1 < len(tok) and _ROMA_DEGER[tok[i + 1]] > v else v
    return toplam if 1 <= toplam <= 39 else None


def say_roma(n: int) -> str:
    """4 -> "IV" (1..39)."""
    out = ""
    for deger, sembol in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= deger:
            out += sembol
            n -= deger
    return out


def roma_mi(key: str) -> bool:
    return key.endswith("-roma")


# --- sözcük önekleri ---------------------------------------------------------------------------------------------
# yazılış (küçük harf) -> (aile tabanı, kanonik tekil sözcük, çoğul mu)
_SOZCUK: dict[str, tuple[str, str, bool]] = {
    "exhibit": ("exhibit", "Exhibit", False), "exhibits": ("exhibit", "Exhibit", True),
    "annex": ("annex", "Annex", False), "annexes": ("annex", "Annex", True),
    "annexure": ("annex", "Annexure", False), "annexures": ("annex", "Annexure", True),
    "appendix": ("appendix", "Appendix", False), "appendixes": ("appendix", "Appendix", True),
    "appendices": ("appendix", "Appendix", True),
    "schedule": ("schedule", "Schedule", False), "schedules": ("schedule", "Schedule", True),
    "attachment": ("attachment", "Attachment", False), "attachments": ("attachment", "Attachment", True),
    "enclosure": ("enclosure", "Enclosure", False), "enclosures": ("enclosure", "Enclosure", True),
}
_SOZCUK_RE = "(?i:" + "|".join(sorted(_SOZCUK, key=len, reverse=True)) + ")"

# kod aileleri: kod -> aile anahtarı ("Exhibit C-1" ve çıplak "C-1" AYNI aile)
_KOD_AILE = {"C": "exhibit-c", "R": "exhibit-r", "CLA": "cla", "RLA": "rla"}
_KOD_DISTINCT = frozenset({"CLA", "RLA"})   # ayırt edici: bağlam aranmadan etiket (birim denetimi geçerse)

# "Exhibit C-1" | "Exhibit 1" | "Exhibit A"
_HEAD_RE = re.compile(
    r"(?<![\w\-–/])(?P<word>" + _SOZCUK_RE + r")(?![" + _L + r"])\s*(?:[-–—:]\s*)?"
    r"(?:(?P<code>CLA|RLA|C|R)\s?[-–]\s?(?P<n1>\d{1,3})|(?P<n2>\d{1,3})|(?P<rom>" + _ROMA_RE + r")|(?P<l>[A-Z]))(?![\w])")
# çıplak "C-1" / "R-1" / "CLA-12"
_BARE_RE = re.compile(r"(?<![\w\-–/.])(?P<code>CLA|RLA|C|R)\s?[-–]\s?(?P<n1>\d{1,3})(?![\w])")

# kuyruk koruması: "C-1.2", "C-1-3", "C-1/2", "C-1,5" (ondalık/alt numara) etiket değildir
_TAIL_BAD_RE = re.compile(r"[.,/\-–]\d")
_TAIL_BAD_NOHYPHEN_RE = re.compile(r"[.,/]\d")   # çoğul sayısal/harfli baş: "Annexes 1-3" aralığına izin

# nicelik birimleri: "Annex 1 days", "Schedule 3 gün" -> etiket değil
_QTY_AFTER_RE = re.compile(
    r"\s*['’]?\s*(?:days?|months?|years?|hours?|times|copies|percent|%|gün\w*|ay\b|aylık|yıl\w*|saat\w*|adet\w*|"
    r"nüsha\w*|kez\b|defa\b|kere\b)", re.IGNORECASE)

# çıplak "C-1"/"R-1" için birim bağlamı (Türkçe + İngilizce): bunlar etiket değildir
_BARE_UNIT_AFTER_RE = re.compile(
    r"\s*['’]?\s*(?:sınıf\w*|blok\w*|plaka\w*|parsel\w*|ada\b|adası|bölge\w*|tip\b|tipi|tipli|model\w*|seri\w*|kat\b|"
    r"katı|kattaki|daire\w*|grup\w*|vitamin\w*|vize\w*|bağımsız|zon\w*|class\b|block\b|grade\b|type\b|visa\b|series\b|"
    r"floor\b|unit\b|lot\b|district\b|area\b|vitamin\b|code\b|kod\w*|numara\w*|nolu\b|sokak\w*|cadde\w*|mah\w*|oda\b|"
    r"odası|pozisyon\w*|seviye\w*|level\b|tier\b|phase\b|faz\w*|ruhsat\w*|yol\w*|hat\b|hattı|ünite\w*|bina\w*|"
    r"building\b|road\b|street\b|route\b|rota\w*|güzergah\w*|"
    # imar/plan lejantı: "R-2 konut alanı lejantında", "C-3 ticaret alanı", "R-1 yerleşik konut alanı" (ek değil, soru da değil)
    r"konut\w*|ticaret\w*|ticari\b|sanayi\w*|yerleşik|yerleşim\w*|turizm\w*|tarım\w*|"
    r"(?:[\wçğıöşüÇĞİÖŞÜ]+\s+){0,2}(?:alan(?:[ıi]|lar\w*)?(?![\wçğıöşü])|alanında|lejant\w*|imar\w*|plan\w*))", re.IGNORECASE)
_BARE_UNIT_BEFORE_RE = re.compile(
    r"(?:ada|parsel|sınıf|sinif|plaka|class|zone|type|grade|blok|block|kat|bölge|bolge|tip|model|vitamin|ruhsat|"
    r"lot|unit|level|phase|tier|visa|vize|grup|group|seri|series|kod|code|hat|yol|route|road|street|oda|room|"
    r"building|bina|imar|plan\w*|lejant\w*|alan[ıi]\w*)\s*[:.]?\s*$", re.IGNORECASE)

# başka belgenin ekine işaret
_DOC_NOUN = (r"(?:agreement|contract|treaty|spa|sha|protocol|convention|code|act|law|laws|regulations?|rules|statute|"
             r"lease|policy|deed|memorandum|mou|terms|charter|bit|decree|constitution|directive|award|order|decision|"
             r"judg[e]?ment|request|statement|memorial|submission|pleadings?|brief|petition|application|motion|report|"
             r"opinion|letter|notice|rejoinder|reply|answer|counter-?memorial|defen[cs]e|claim|notification|complaint)")
_DET = r"(?:the|that|such|our|its|his|her|their|claimants?['’]s?|respondents?['’]s?|claimant['’]|respondent['’])"
_FOREIGN_AFTER_RE = re.compile(
    r"\s*(?:,\s*)?(?:of|to|under|in|from|attached\s+to|annexed\s+to|appended\s+to|forming\s+part\s+of|"
    r"contained\s+in|enclosed\s+with)\s+" + _DET + r"\s+(?:[\w’'\-]+\s+){0,3}?" + _DOC_NOUN + r"(?![\w])",
    re.IGNORECASE)
# Türkçede yalnız İYELİK/TAMLAMA hâli başka belgenin ekini gösterir ("Sözleşmenin Annex 2"); belirtme hâli ("sözleşmeyi Exhibit
# C-1 olarak sunduk") bu dilekçenin kendi ekidir
_TR_GEN = (r"(?:sözleşme(?:nin|sinin)|şartname(?:nin|sinin)|protokol(?:ün|ünün)|kanun(?:un|unun)|yönetmeli(?:ğin|ğinin)|"
           r"poliçe(?:nin|sinin)|mukavele(?:nin|sinin)|anlaşma(?:nın|sının))")
_FOREIGN_BEFORE_RE = re.compile(
    r"(?:(?:" + _DOC_NOUN + r")(?:['’]s)?|" + _TR_GEN + r")\s*$", re.IGNORECASE)
_PREV_SUBMITTED_RE = re.compile(
    r"(?:previously|already|earlier)\s+(?:submitted|filed|produced|exhibited)|on\s+the\s+record|filed\s+(?:with|together\s+with)\s+"
    + _DET + r"\s+(?:[\w’'\-]+\s+){0,2}?" + _DOC_NOUN, re.IGNORECASE)

# --- belge bağlamı -------------------------------------------------------------------------------------------------
_TAHKIM_RE = re.compile(
    r"(?<![\w])(?:Exhibits?|EXHIBITS?|Claimants?|CLAIMANTS?|Respondents?|RESPONDENTS?|Tribunal|TRIBUNAL|"
    r"Statement\s+of\s+(?:Claim|Defence|Defense)|Request\s+for\s+Arbitration|Memorial|Witness\s+Statement)(?![\w])")
_TR_KELIME_RE = re.compile(
    r"(?<![\w])(?:ve|bir|bu|ile|için|olarak|davacı|davalı|mahkeme\w*|dilekçe\w*|sayın|hakkında|ise|değil|tarafından|"
    r"müvekkil\w*|vekili|talep\w*|karar\w*)(?![\w])", re.IGNORECASE)
_TR_HARF_RE = re.compile(r"[çğışöüÇĞİŞÖÜ]")
_PAREN_BARE_RE = re.compile(r"[(\[]\s*(CLA|RLA|C|R)\s?[-–]\s?(\d{1,3})\s*[)\]]")


@dataclass(frozen=True)
class Baglam:
    """Belge düzeyi bağlam (``baglam``)."""
    tahkim: bool = False            # Exhibit / Claimant / Respondent / Tribunal … geçiyor
    turkce: bool = False            # belge belirgin biçimde Türkçe
    seri: frozenset = frozenset()   # parantez içinde tek başına etiketle ≥2 farklı numarası geçen kodlar ("C", "R")
    exhibit: bool = False           # belgenin kendi delilleri Exhibit / C- / R- ailesinde (sahibi belirsiz Annex'i sordurur)


# belgenin KENDİ delil ailesi Exhibit: "Exhibit C-1", "Exhibit 3", "Exhibits A and B" (S28/İş 5: çıplak Annex/Schedule/Appendix
# bu durumda büyük olasılıkla bir sözleşmenin ekidir)
_EXHIBIT_AILE_RE = re.compile(
    r"(?<![\w\-–/])(?i:exhibits?)(?![" + _L + r"])\s*(?:[-–—:]\s*)?(?:(?:CLA|RLA|C|R)\s?[-–]\s?\d|\d|" + _ROMA_RE + r"(?![\w])|[A-Z](?![\w]))")


def baglam(paras: list[str]) -> Baglam:
    """Belgenin tahkim / Türkçe / parantez-serisi / Exhibit-ailesi bağlamı (tek geçişte)."""
    text = "\n".join(paras)
    tahkim = bool(_TAHKIM_RE.search(text))
    turkce = len(_TR_KELIME_RE.findall(text)) >= 5 or len(_TR_HARF_RE.findall(text)) >= 30
    nums: dict[str, set[int]] = {}
    for m in _PAREN_BARE_RE.finditer(text):
        nums.setdefault(m.group(1), set()).add(int(m.group(2)))
    exhibit = bool(_EXHIBIT_AILE_RE.search(text))
    if not exhibit and tahkim:
        # tahkim bağlamında çıplak "C-1" / "R-1" de Exhibit ailesidir (imar/plaka/sınıf gibi birim bağlamları sayılmaz)
        exhibit = any(not _birim_var(text, m.start(), m.end()) and _kuyruk_temiz(text, m.end())
                      for m in _BARE_RE.finditer(text) if m.group("code") in ("C", "R"))
    return Baglam(tahkim, turkce, frozenset(k for k, v in nums.items() if len(v) >= 2), exhibit)


# --- grup ----------------------------------------------------------------------------------------------------------


@dataclass
class Grup:
    """Bir etiket atfı (ya da ',', 've', 'to' ile bağlı etiket grubu).
    ``tokens``: [(numara, başlangıç, bitiş, ham)] · ``mids``: aralık ortaları [(numara, ekleneceği konum)].
    ``family``: "L:<aile anahtarı>" · ``accepted``: kural yolunda ek sayılır (False = aday/soru) · ``hint``: dilekçedeki
    kısa belge adı (parantez içi ya da liste maddesi), yoksa boş."""
    tokens: list[tuple[int, int, int, str]]
    mids: list[tuple[int, int]] = field(default_factory=list)
    family: str = ONEK
    accepted: bool = False
    hint: str = ""
    rejected: bool = False   # açıkça ad/yapı adı parçası (tırnak içi ad, "… olarak anılan"): ek değil, soru da değil


def _harf_no(ch: str) -> int:
    return ord(ch) - 64


def _kuyruk_temiz(text: str, end: int, aralik_ok: bool = False) -> bool:
    return not (_TAIL_BAD_NOHYPHEN_RE if aralik_ok else _TAIL_BAD_RE).match(text, end)


_SEP_LIST_RE = re.compile(r"\s*,\s*(?:(?:and|or)\s+|&\s*)?|\s+(?:and|or)\s+|\s*&\s*", re.IGNORECASE)
_SEP_RANGE_RE = re.compile(r"\s+(?:to|through|thru|until)\s+|\s*[–—]\s*|\s+-\s+", re.IGNORECASE)
_SEP_RANGE_PLAIN_RE = re.compile(r"-")   # yalnız çoğul sayısal/harfli baş + bitişik: "Annexes 1-3"


def _sonraki_kod(text: str, pos: int, kod: str) -> Optional[tuple[int, int, int]]:
    m = re.compile(r"(?:(?i:exhibits?)\s+)?(" + re.escape(kod) + r")\s?[-–]\s?(\d{1,3})(?![\w])").match(text, pos)
    if m and _kuyruk_temiz(text, m.end()):
        return int(m.group(2)), m.start(), m.end()
    return None


def _sonraki_say(text: str, pos: int) -> Optional[tuple[int, int, int]]:
    m = re.compile(r"(\d{1,3})(?![\w])").match(text, pos)
    if m and _kuyruk_temiz(text, m.end()) and not _QTY_AFTER_RE.match(text, m.end()):
        return int(m.group(1)), m.start(), m.end()
    return None


def _sonraki_harf(text: str, pos: int) -> Optional[tuple[int, int, int]]:
    m = re.compile(r"([A-Z])(?![\w])").match(text, pos)
    if m:
        return _harf_no(m.group(1)), m.start(), m.end()
    return None


def _sonraki_roma(text: str, pos: int) -> Optional[tuple[int, int, int]]:
    m = re.compile(r"(" + _ROMA_RE + r")(?![\w])").match(text, pos)
    if m:
        n = roma_say(m.group(1))
        if n:
            return n, m.start(), m.end()
    return None


def _genislet(text: str, kind: str, kod: str, ilk: tuple[int, int, int], coğul: bool
              ) -> tuple[list[tuple[int, int, int]], list[tuple[int, int]]]:
    """İlk etiketten sonra 've/,/or/&' listesi ve 'to/through/–' aralığı. Kod ailelerinde her halka kendi kodunu taşır
    ("C-1, C-2 and C-3"); sayısal/harfli ailelerde yalnız çoğul baş ("Annexes 1 and 2") listeyi genişletir."""
    if kind != "kod" and not coğul:
        return [ilk], []
    nx = {"kod": lambda t, p: _sonraki_kod(t, p, kod), "say": _sonraki_say, "harf": _sonraki_harf,
          "roma": _sonraki_roma}[kind]
    toks = [ilk]
    mids: list[tuple[int, int]] = []
    while True:
        cur = toks[-1][2]
        lm = _SEP_LIST_RE.match(text, cur)
        if lm:
            nxt = nx(text, lm.end())
            if nxt:
                toks.append(nxt)
                continue
        rm = _SEP_RANGE_RE.match(text, cur)
        if not rm and kind != "kod" and coğul:
            rm = _SEP_RANGE_PLAIN_RE.match(text, cur)
        if rm:
            nxt = nx(text, rm.end())
            if nxt and nxt[0] > toks[-1][0] and nxt[0] - toks[-1][0] <= 150:
                prev = toks[-1]
                mids.extend((mid, prev[2]) for mid in range(prev[0] + 1, nxt[0]))
                toks.append(nxt)
                continue
        break
    return toks, mids


def _ipucu(text: str, ilk_bas: int, son_bit: int) -> str:
    """Etiketin yanında yazılı kısa belge adı: "(Exhibit C-1: Share Purchase Agreement)", liste maddesi
    "Exhibit C-1 – Share Purchase Agreement" ya da "the Share Purchase Agreement (Exhibit C-1)"."""
    if ilk_bas > 0 and text[ilk_bas - 1] in "([":
        mh = re.match(r"\s*[:;,\-–—]\s*([^)\]\n]{2,200})[)\]]", text[son_bit:])
        if mh:
            return mh.group(1).strip()
        before = text[:ilk_bas - 1].rstrip()
        words = before.split()
        run: list[str] = []
        for w in reversed(words[-9:]):
            core = w.strip(".,;:()\"'“”")
            if core and (core[:1].isupper() or core.lower() in ("of", "and", "for", "the", "on", "to", "in", "&")):
                run.insert(0, core)
            else:
                break
        while run and run[0].lower() in ("of", "and", "for", "the", "on", "to", "in", "&"):
            run.pop(0)
        while run and run[-1].lower() in ("of", "and", "for", "the", "on", "to", "in", "&"):
            run.pop()
        if run and len(" ".join(run)) >= 4 and not re.fullmatch(r"(?i:see|cf|compare|and|the)", " ".join(run)):
            return " ".join(run)
        return ""
    lead = text[:ilk_bas]
    if re.fullmatch(r"\s*(?:\d{1,3}\s*[.)]\s*|[•\-–*]\s*)?", lead):
        # liste maddesi: etiketten sonra AÇIK ayırıcı ("Exhibit C-5: Share Purchase Agreement", "Annex 2 – Fiyat Listesi")
        mh = re.match(r"\s*[:\-–—)]\s*(\S.{2,159}?)\s*$", text[son_bit:], re.DOTALL)
        if mh and not mh.group(1).startswith(("(", "[")):
            t = re.split(r"(?<=[a-z0-9\)])\.\s+(?=[A-Z])", mh.group(1))[0].strip()
            return t[:160]
    # etiketten hemen sonra parantez: "Exhibit R-4 (Letter of Intent)"
    mp = re.match(r"\s*\(([A-Z][^()\n]{2,100})\)", text[son_bit:])
    if mp:
        return mp.group(1).strip()
    return ""


def _birim_var(text: str, bas: int, bit: int) -> bool:
    """Çıplak C-/R- etiketinde Türkçe/İngilizce birim bağlamı: etiket değildir."""
    if _BARE_UNIT_AFTER_RE.match(text, bit):
        return True
    return bool(_BARE_UNIT_BEFORE_RE.search(text[max(0, bas - 24):bas]))


def _yabanci_mi(text: str, bas: int, bit: int) -> bool:
    """Atıf başka bir belgenin (sözleşme, mevzuat, önceki dilekçe) ekini mi gösteriyor."""
    if _FOREIGN_AFTER_RE.match(text, bit):
        return True
    if _FOREIGN_BEFORE_RE.search(text[max(0, bas - 40):bas]):
        return True
    return bool(_PREV_SUBMITTED_RE.search(text[bit:bit + 120]))


# --- S28/İş 4: Türkçe (tahkim olmayan) belgede sözcük önekli yabancı etiket ------------------------------------------
# Türkçe dilekçede "Annex 2"/"Schedule 3" çoğunlukla bir ad ya da yapı adının parçasıdır ("'Shift Schedule 2' isimli çizelge",
# "Annex 2 olarak anılan ek bina"). Yalnız parantez içinde tek başına ya da açık ek bağlamında ("(Annex 2)", "Annex 2 olarak
# sunulan", "ekte sunulan Annex 2") ek sayılır; tırnak içinde bir adın parçasıysa ya da adlandırma kalıbı varsa hiç sayılmaz
# (soru da çıkmaz); geri kalanı aday (soru) olur.
_AD_AILELERI = frozenset({"annex", "schedule", "appendix", "attachment", "enclosure"})
_ACIK_EK_SONRA_RE = re.compile(
    r"\s*(?:['’ʼ][" + _L + r"]{1,4})?\s*(?:olarak\s+(?:sunul|sunduk|sunuyor|sunmaktay|eklen|eklediğ|ekle|ibraz|dosyaya|mahkemeye|"
    r"tevdi|takdim|ilişik|ekte|ekinde)|(?:ekte|ekinde|ekli|ilişikte)(?![" + _L + r"]))", re.IGNORECASE)
_ACIK_EK_ONCE_RE = re.compile(
    r"(?<![" + _L + r"])(?:ekte|ekteki|ekli|ekinde|ilişikte|ilişikteki|ilişik)\s+(?:(?:sunulan|ibraz\s+edilen|eklenen)\s+)?$",
    re.IGNORECASE)
_ADLANDIRMA_SONRA_RE = re.compile(
    r"""['’ʼ"”]?\s*(?:isimli|adlı|adli|isminde\w*|adında\w*|adındaki|ismindeki|denilen|denen|diye\s+(?:anılan|bilinen|adlandırılan)|"""
    r"""olarak\s+(?:anılan|adlandırılan|adlandırılmış|bilinen|geçen))""", re.IGNORECASE)
_ACILIS_TIRNAK_RE = re.compile(r"""(?:^|[\s(\[])(['‘"“])""")
_KAPANIS_TIRNAK_RE = re.compile(r"""['’ʼ"”](?=[\s.,;:)\]]|$)""")
_PAREN_ONCE_RE = re.compile(r"""[(\[]\s*(?:(?i:bkz|bakınız|bknz|bk)\.?\s*[:\-–]?\s*)?$""")
_PAREN_SONRA_RE = re.compile(r"""\s*(?:[)\]]|[:;,\-–—]\s*[^)\]\n]{2,200}[)\]])""")


def _yerel_turkce(text: str) -> bool:
    """Paragraf kendi başına Türkçe mi (kısa kalıplarda belge düzeyi ölçüt yetmeyebilir)."""
    return len(_TR_HARF_RE.findall(text)) >= 2 or len(_TR_KELIME_RE.findall(text)) >= 2


def _tirnak_icinde_ad(text: str, bas: int) -> bool:
    """Etiket, açılmış ve henüz kapanmamış bir tırnağın İÇİNDE ve tırnağın ilk sözcüğü değil ("'Shift Schedule 2' isimli …")."""
    seg = text[max(0, bas - 80):bas]
    son = None
    for m in _ACILIS_TIRNAK_RE.finditer(seg):
        son = m
    if son is None:
        return False
    icerik = seg[son.end():]
    return bool(icerik.strip()) and not _KAPANIS_TIRNAK_RE.search(icerik)


def _tr_ad_karari(text: str, bas: int, bit: int) -> str:
    """Türkçe, tahkim olmayan belgede sözcük önekli etiket kararı: "kabul" | "sor" | "red"."""
    if _ADLANDIRMA_SONRA_RE.match(text, bit) or _tirnak_icinde_ad(text, bas):
        return "red"
    if (_PAREN_ONCE_RE.search(text[max(0, bas - 14):bas]) and _PAREN_SONRA_RE.match(text, bit)
            or _ACIK_EK_SONRA_RE.match(text, bit) or _ACIK_EK_ONCE_RE.search(text[max(0, bas - 40):bas])):
        return "kabul"
    return "sor"


# --- S28/İş 5: Exhibit ailesi olan tahkim belgesinde sahibi belirsiz Annex / Schedule / Appendix ------------------------
_SAHIBI_BELIRSIZ = frozenset({"annex", "schedule", "appendix"})
_KENDI_SONRA_RE = re.compile(
    r"(?:.{0,40}?(?:attached|enclosed|annexed|appended|submitted|filed|produced)\s+(?:hereto|herewith|to\s+(?:this|our)\b)"
    r"|[^.;]{0,25}?\b(?:is|are)\s+(?:hereby\s+)?(?:attached|enclosed|annexed|appended)\b(?!\s+to\s+(?:the|that|such)\b))",
    re.IGNORECASE | re.DOTALL)
_KENDI_ONCE_RE = re.compile(r"(?:attached|enclosed|annexed|appended|submitted|filed|produced)\s+(?:hereto\s+)?as\s*$", re.IGNORECASE)


def _kendi_isareti(text: str, bas: int, bit: int) -> bool:
    return bool(_KENDI_SONRA_RE.match(text, bit) or _KENDI_ONCE_RE.search(text[max(0, bas - 30):bas]))


def gruplar(text: str, ctx: Optional[Baglam] = None) -> list[Grup]:
    """Paragraftaki tüm etiket grupları, konum sırasıyla. Grup VARLIĞI ve sırası bağlamdan bağımsızdır (aday anahtarı
    kararlı kalır); ``accepted`` bağlama bakar (``ctx`` None ise hiçbiri kabul edilmez)."""
    hits: list[tuple[int, int, str, object]] = []   # (başlangıç, bitiş, tür, eşleşme)
    for m in _HEAD_RE.finditer(text):
        hits.append((m.start(), m.end(), "head", m))
    for m in _BARE_RE.finditer(text):
        hits.append((m.start(), m.end(), "bare", m))
    hits.sort(key=lambda h: (h[0], -h[1]))
    out: list[Grup] = []
    consumed = -1
    for s, e, tur, m in hits:
        if s < consumed:
            continue
        if tur == "head":
            word = m.group("word")
            base, canon, coğul = _SOZCUK[word.lower()]
            cap = word[:1].isupper()
            if m.group("code"):
                if base != "exhibit":
                    continue   # "Annex C-1": tanımlı bir aile değil
                kod = m.group("code")
                kind, fam, num = "kod", _KOD_AILE[kod], int(m.group("n1"))
            elif m.group("n2"):
                kind, kod, fam, num = "say", "", base, int(m.group("n2"))
            elif m.group("rom"):
                num = roma_say(m.group("rom"))
                if not num:
                    continue   # "Annex IIII", "Annex VX": geçerli Roma rakamı değil
                kind, kod, fam = "roma", "", base + "-roma"
            else:
                kind, kod, fam, num = "harf", "", base + "-letter", _harf_no(m.group("l"))
            if not _kuyruk_temiz(text, e, aralik_ok=coğul and kind != "kod"):
                continue
            if kind == "say" and _QTY_AFTER_RE.match(text, e):
                continue
            ilk = (num, s, e)
            # kod ailesinde "Exhibit C-1": gövde metni kodun başladığı yer değil, sözcüğün başı (ham = tüm ifade)
            sistem = "wordform"
        else:
            kod = m.group("code")
            if not _kuyruk_temiz(text, e):
                continue
            if kod not in _KOD_DISTINCT and _birim_var(text, s, e):
                continue
            if kod in _KOD_DISTINCT and _BARE_UNIT_AFTER_RE.match(text, e):
                continue
            cap, coğul, kind, fam, num = True, False, "kod", _KOD_AILE[kod], int(m.group("n1"))
            ilk = (num, s, e)
            sistem = "bare"
        toks3, mids = _genislet(text, kind, kod, ilk, coğul)
        if kind == "say" and (_QTY_AFTER_RE.match(text, toks3[-1][2])):
            continue
        son_bit = toks3[-1][2]
        consumed = son_bit
        tokens = [(n, a, b, text[a:b]) for n, a, b in toks3]
        accepted = False
        rejected = False
        if ctx is not None:
            tr_ad = (sistem == "wordform" and kind != "kod" and base in _AD_AILELERI and not ctx.tahkim
                     and (ctx.turkce or _yerel_turkce(text)))
            karar = _tr_ad_karari(text, s, son_bit) if tr_ad else ""   # S28/İş 4: Türkçe belgede ad/yapı adı parçası
            if karar == "red":
                rejected = True
            elif _yabanci_mi(text, s, son_bit):
                accepted = False
            elif sistem == "wordform":
                # küçük harfli sayısal/harfli biçim ("see annex 1") aday; kod biçimi her harfte güvenilir
                accepted = cap or kind == "kod"
                if accepted and tr_ad:
                    accepted = karar == "kabul"
                elif (accepted and kind != "kod" and base in _SAHIBI_BELIRSIZ and ctx.exhibit
                      and not _kendi_isareti(text, s, son_bit)):
                    accepted = False   # S28/İş 5: kendi delilleri Exhibit ailesindeyken çıplak Annex … sözleşmenin eki olabilir
            else:   # çıplak C-/R-/CLA-/RLA-
                if kod in _KOD_DISTINCT:
                    accepted = True
                elif ctx.tahkim:
                    accepted = True
                else:
                    sole = s > 0 and text[s - 1] in "([" and son_bit < len(text) and text[son_bit] in ")]"
                    accepted = bool(sole and kod in ctx.seri and not ctx.turkce)
        out.append(Grup(tokens, mids, ONEK + fam, accepted, _ipucu(text, s, son_bit), rejected))
    return out


# --- ailelerin okunur etiketi ------------------------------------------------------------------------------------


def aile_anahtari(family: str) -> str:
    return family[len(ONEK):] if family.startswith(ONEK) else family


def _kelime(raws: list[str]) -> str:
    """Ailede dilekçenin kullandığı sözcük (kanonik tekil); sözcüksüz (çıplak "C-1") ise boş."""
    for r in raws:
        m = re.match(r"(?i:" + "|".join(sorted(_SOZCUK, key=len, reverse=True)) + r")(?![" + _L + r"])", r.strip())
        if m:
            return _SOZCUK[m.group(0).lower()][1]
    return ""


def onek_ve_harfli(key: str, raws: list[str]) -> tuple[str, bool]:
    """(okunur önek, harfli mi): "Exhibit C-", "C-", "Annex ", "Appendix " …"""
    kelime = _kelime(raws)
    for kod, ak in _KOD_AILE.items():
        if ak == key:
            return (f"{kelime or 'Exhibit'} {kod}-" if kelime else f"{kod}-"), False
    harfli = key.endswith("-letter")
    taban = key[:-len("-letter")] if harfli else (key[:-len("-roma")] if roma_mi(key) else key)
    sozc = kelime or taban.capitalize()
    return f"{sozc} ", harfli


def okunur_etiket(onek: str, harfli: bool, numara: int, roma: bool = False) -> str:
    return f"{onek}{say_roma(numara) if roma else chr(64 + numara) if harfli else numara}"


# --- ailelerin tutarlılık denetimi ----------------------------------------------------------------------------------


@dataclass
class AileDizisi:
    """Bir ailenin denetime girecek özeti: dilekçedeki atıflar (numara + konum) ve numaraya bağlı kısa belge adları."""
    key: str
    onek: str
    harfli: bool
    roma: bool = False
    # (numara, paragraf, karakter başı, ipucu) — yalnız gerçek atıflar (aralık orta numaraları dahil değil)
    atiflar: list[tuple[int, int, int, str]] = field(default_factory=list)
    mids: set[int] = field(default_factory=set)


def _anlamli(ipucu: str) -> frozenset:
    return frozenset(w for w in re.findall(r"[^\W\d_]{4,}", ipucu.lower()))


#: Tahkim delil / hukuki dayanak aileleri: deliller yazılar boyunca ardışık numaralanır ("C-1 to C-4", sonra "C-12" olağandır),
#: bu yüzden atlama notu üretilmez (mükerrer ve sıra bozukluğu notları kalır). Annex/Appendix/Schedule ailelerinde atlama notu kalır.
_ATLAMASIZ_AILELER = frozenset({"exhibit", "exhibit-letter", "exhibit-roma", "exhibit-c", "exhibit-r", "cla", "rla"})


def aile_sorunlari(aileler: list[AileDizisi]) -> list[ConsistencyIssue]:
    """Her ailenin dizisi KENDİ İÇİNDE denetlenir: mükerrer numara, atlama (en küçük ile en büyük kullanılan numara
    arasındaki boşluk; devam eden numaralandırmada "C-45 …" başlangıcı atlama sayılmaz), sıra kayması. YALNIZ bilgi
    uyarısıdır: numara önerisi/soru üretmez; dilekçe metni mesaja girmez (yalnız etiket)."""
    out: list[ConsistencyIssue] = []
    for f in aileler:
        if not f.atiflar:
            continue
        lab = lambda n, f=f: okunur_etiket(f.onek, f.harfli, n, f.roma)   # noqa: E731
        ad = f.onek.rstrip(" -")
        by_num: dict[int, list[frozenset]] = {}
        for n, _p, _c, ip in f.atiflar:
            if ip:
                by_num.setdefault(n, []).append(_anlamli(ip))
        for n in sorted(by_num):
            sets = [s for s in by_num[n] if s]
            if any(not (a & b) for i, a in enumerate(sets) for b in sets[i + 1:]):
                out.append(ConsistencyIssue(
                    type=ConsistencyIssueType.LABEL_DUPLICATE_NUMBER, annex_numbers=[n],
                    message=f"{lab(n)} numarası birden fazla farklı belge için kullanılmış görünüyor. Bilgi amaçlıdır; "
                            "bu etiketler otomatik değiştirilmez."))
        explicit = {n for n, *_ in f.atiflar} | f.mids
        lo, hi = min(explicit), max(explicit)
        missing = [n for n in range(lo, hi + 1) if n not in explicit]
        if missing and f.key not in _ATLAMASIZ_AILELER:
            out.append(ConsistencyIssue(
                type=ConsistencyIssueType.LABEL_SKIPPED_NUMBER, annex_numbers=missing,
                message=f"{ad} etiketlerinde sıra atlanmış; kullanılmayan etiket(ler): "
                        + ", ".join(lab(n) for n in missing[:20]) + (" …" if len(missing) > 20 else "")
                        + ". Bilgi amaçlıdır; etiketler otomatik değiştirilmez."))
        ilk: dict[int, tuple[int, int]] = {}
        for n, p, c, _ip in f.atiflar:
            ilk[n] = min(ilk.get(n, (10**9, 10**9)), (p, c))
        seq = [n for n, _ in sorted(ilk.items(), key=lambda kv: kv[1])]
        peak = 0
        bad: list[int] = []
        for n in seq:
            if n < peak:
                bad.append(n)
            peak = max(peak, n)
        if bad:
            out.append(ConsistencyIssue(
                type=ConsistencyIssueType.LABEL_OUT_OF_ORDER, annex_numbers=sorted(set(bad)),
                message=f"{ad} etiketleri metindeki ilk geçiş sırasına göre artmıyor (sıra kayması): "
                        + " → ".join(lab(n) for n in seq) + ". Bilgi amaçlıdır; etiketler otomatik değiştirilmez."))
    return out


def aile_ozeti(f: AileDizisi, annex_numbers: dict[int, int]) -> EtiketAilesi:
    """``annex_numbers``: etiket numarası -> dahili ek numarası."""
    nums = sorted(annex_numbers)
    return EtiketAilesi(
        anahtar=f.key, onek=f.onek, harfli=f.harfli,
        etiketler=[okunur_etiket(f.onek, f.harfli, n, f.roma) for n in nums],
        annex_numbers=[annex_numbers[n] for n in nums])
