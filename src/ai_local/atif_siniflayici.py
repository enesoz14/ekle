"""Y1/Y4/Y6: dilekçedeki şüpheli ve aday ek atıfları için YEREL yapay zekâ sınıflayıcı.

Kural yolunun (``petition_analyzer``) emin olamadığı atıflar için ``karar`` önerir:
    bu_dilekce   atıf BU dilekçeye eklenen belgeye işaret ediyor
    baska_belge  atıf başka bir belgenin (sözleşme, rapor, karşı taraf/önceki dilekçe) ekine işaret ediyor
    atif_degil   ek atfı değil ("ek 3 gün süre")

Güvenlik ilkeleri (plan §1.4):
    * Modele YALNIZ atfın cümlesi + bir önceki cümle gider; dilekçenin tamamı gitmez. Dilekçe başına TEK toplu çağrı.
    * DAYANAK ŞARTI: ``alinti`` ilgili paragrafta (NBSP/NFC/boşluk/büyük-küçük harf normalize edilerek) birebir
      bulunmalı; karar ``bu_dilekce`` ise ``ek_no`` alıntıda geçmeli, atfın numarasıyla çelişmemeli ve alıntı atfın
      karakter aralığına değmeli. Sağlanmayan öğenin sonucu ATILIR (karar üretilmez → A yolu gibi işaretsiz sorulur).
      Yapay zekâ yeni ek numarası UYDURAMAZ: ``ek_no`` her zaman atfın kendi numaralarından biridir.
    * temperature 0, sabit tohum; çağrı yalnız ``src/ai_local/ollama_client.py`` üzerinden. Ollama yok / zaman aşımı /
      bozuk JSON → boş sonuç (A yolu); uygulama çökmez, ``SiniflayiciSonucu.mesaj`` kısa kullanıcı bilgisi taşır.
    * Hiçbir mod numara düzeltmesini onaysız uygulatmaz (bu modül numaralandırmaya hiç dokunmaz).

Mod (``dilekce_yz_modu`` ayarı): A yalnız kural (bu modül çağrılmaz) · B yapay zekâ önerir, avukat onaylar (pencerede
ön-işaret + gerekçe + güven) · C güven eşiğini aşanlar onaysız uygulanır, eşik altı B gibi sorulur. Y5 için saf
fonksiyonlar: ``plan_mode`` (anahtar kümeleri) ve ``apply_mode`` (analiz + kararlar → mod uygulanmış analiz).
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from src.ai_local import ollama_client
from src.models.schemas import AnnexReference, PetitionAnalysis, ReferenceVerdict

log = logging.getLogger("ekle.yz")

# --------------------------------------------------------------------------- sabitler
#: Y2 ölçümüyle seçilen varsayılan sınıflayıcı modeli (ayar: ``dilekce_yz_model``).
VARSAYILAN_MODEL = "qwen2.5:7b"
#: Dilekçe başına toplam süre sınırı (saniye); aşılırsa sonuç atılır (A yolu).
TOPLAM_SURE_SN = 60.0
SEED = 20261112
#: Tek çağrıya sığacak en çok öğe (fazlası sınıflanmaz → işaretsiz sorulur).
EN_COK_OGE = 10
#: Modele giden cümle/önceki cümle üst sınırı (karakter).
CUMLE_SINIRI = 420
#: Tür modeli (Y4) güven alt sınırı.
TUR_EN_AZ_GUVEN = 70

KARARLAR = ("bu_dilekce", "baska_belge", "atif_degil")
KAYNAK_SUPHELI, KAYNAK_ADAY, KAYNAK_ONERI = "supheli", "aday", "oneri"
MODLAR = ("A", "B", "C")

_SYSTEM = "Sen Türk hukuk dilekçelerindeki ek atıflarını sınıflandıran bir asistansın. Yalnızca geçerli JSON döndür."


# --------------------------------------------------------------------------- yardımcılar (metin)
_NBSP = (" ", " ", " ", " ")
_CHAR_MAP = {
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
    "‘": "'", "’": "'", "‛": "'", "`": "'", "´": "'",
    "“": '"', "”": '"',
}


def _tr_fold_char(ch: str) -> str:
    """Tek karakter: NBSP→boşluk, tire/tırnak varyantları→ASCII, Türkçe'ye duyarlı küçük harf, ı→i."""
    if ch in _NBSP:
        return " "
    ch = _CHAR_MAP.get(ch, ch)
    if ch == "İ":
        return "i"
    if ch == "I":
        return "i"
    low = ch.lower()
    if len(low) != 1:
        return ch
    return "i" if low == "ı" else low


def _norm_with_map(text: str) -> tuple[str, Optional[list[int]]]:
    """Karşılaştırma biçimi + (normalize indeks → özgün indeks) haritası. Boşluk dizileri tek boşluğa iner.
    Metin NFC değilse (birleşik aksan) harita güvenilmez: ``None`` döner (yalnız alt dize denetimi yapılır)."""
    if unicodedata.normalize("NFC", text) != text:
        text = unicodedata.normalize("NFC", text)
        mapped = False
    else:
        mapped = True
    out: list[str] = []
    idx: list[int] = []
    prev_space = True
    for i, ch in enumerate(text):
        c = _tr_fold_char(ch)
        if c.isspace():
            if prev_space:
                continue
            c = " "
            prev_space = True
        else:
            prev_space = False
        out.append(c)
        idx.append(i)
    while out and out[-1] == " ":
        out.pop()
        idx.pop()
    return "".join(out), (idx if mapped else None)


def _norm(text: str) -> str:
    return _norm_with_map(text)[0]


def _strip_quote(q: str) -> str:
    """Modelin eklediği [[ ]] işaretlerini, tırnakları ve uç noktalama/üç noktayı temizler."""
    q = q.replace("[[", "").replace("]]", "")
    q = q.strip().strip("\"'“”‘’«»").strip()
    q = re.sub(r"^(?:\.{2,}|…)\s*|\s*(?:\.{2,}|…)$", "", q)
    return q.strip()


def _find_all(hay: str, needle: str) -> list[int]:
    out, pos = [], hay.find(needle)
    while pos >= 0:
        out.append(pos)
        pos = hay.find(needle, pos + 1)
    return out


def _digit_in(n: int, text: str) -> bool:
    return re.search(rf"(?<!\d){n}(?!\d)", text) is not None


# --------------------------------------------------------------------------- öğe toplama
@dataclass
class _Oge:
    """Sınıflanacak tek soru öğesi (şüpheli atıf, aday grubu ya da önerilen ek)."""

    no: int
    kaynak: str
    anahtar: tuple[int, int]
    paragraf: int
    numaralar: list[int]
    ifadeler: list[str]
    bas: int                    # atıfların paragraf içi kapsayıcı aralığı
    bit: int
    cumle: str = ""             # işaretli (``[[ ]]``) atıf cümlesi
    onceki: str = ""            # bir önceki cümle
    ham_cumle: str = ""         # işaretsiz cümle (alıntı yedek denetimi)
    para_norm: str = ""
    para_map: Optional[list[int]] = None
    onceki_norm: str = ""
    ifade_metni: str = ""       # paragraftaki atıf aralığının (bas:bit) özgün metni: kod tarafı ``alinti`` (dayanak)


def _son_cumle(text: str, sentence_bounds: Callable[[str, int], tuple[int, int]]) -> str:
    t = text.rstrip()
    if not t:
        return ""
    a, b = sentence_bounds(t, max(0, len(t) - 1))
    return t[a:b].strip()


def _kes(s: str, n: int = CUMLE_SINIRI) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _cumleleri_cikar(analysis: PetitionAnalysis, o: _Oge) -> None:
    """Atıf cümlesi (atıf [[ ]] içinde) ve bir önceki cümle. Yalnız bunlar modele gider."""
    from src.parsers.petition_analyzer import _sentence_bounds

    paras = analysis.paragraphs
    p = paras[o.paragraf] if 0 <= o.paragraf < len(paras) else ""
    s0, e0 = _sentence_bounds(p, o.bas)
    if e0 < o.bit:                    # grup cümle sınırını aşıyorsa cümle grubun sonuna uzatılır
        e0 = o.bit
    sent = p[s0:e0]
    a, b = o.bas - s0, o.bit - s0
    if 0 <= a <= b <= len(sent) and b > a:
        marked = sent[:a] + "[[" + sent[a:b] + "]]" + sent[b:]
    else:
        marked = sent
    prev = ""
    if s0 > 0:
        ps, _pe = _sentence_bounds(p, max(0, s0 - 2))
        prev = p[ps:s0].strip()
    else:   # PDF dilekçede cümle önceki paragrafa taşabilir
        for j in range(o.paragraf - 1, max(-1, o.paragraf - 3), -1):
            if paras[j].strip():
                prev = _son_cumle(paras[j], _sentence_bounds)
                break
    o.cumle, o.ham_cumle, o.onceki = _kes(marked), _kes(sent), _kes(prev)
    o.para_norm, o.para_map = _norm_with_map(p)
    o.onceki_norm = _norm(prev)
    o.ifade_metni = " ".join(p[o.bas:o.bit].split())[:200]


def _ogeleri_topla(analysis: PetitionAnalysis) -> list[_Oge]:
    """Şüpheli + aday + önerilen ek öğeleri (anahtar başına bir öğe), sabit sırayla."""
    from src.parsers.petition_analyzer import candidate_key, foreign_key

    ogeler: list[_Oge] = []

    def real(r: AnnexReference) -> bool:
        return not (r.char_start == r.char_end and not r.raw_text)   # aralık ortaları ayrı soru değildir

    sup: dict[tuple[int, int], list[AnnexReference]] = {}
    for r in analysis.foreign_references:
        if real(r):
            sup.setdefault(foreign_key(analysis, r), []).append(r)
    for k, refs in sup.items():
        ogeler.append(_Oge(0, KAYNAK_SUPHELI, k, refs[0].paragraph_index,
                           sorted({r.annex_number for r in refs if r.annex_number is not None}),
                           [r.raw_text for r in refs], min(r.char_start for r in refs), max(r.char_end for r in refs)))
    ad: dict[tuple[int, int], list[AnnexReference]] = {}
    for r in analysis.candidate_references:
        if real(r):
            ad.setdefault(candidate_key(analysis, r), []).append(r)
    for k, refs in ad.items():
        ogeler.append(_Oge(0, KAYNAK_ADAY, k, refs[0].paragraph_index,
                           sorted({r.annex_number for r in refs if r.annex_number is not None}),
                           [r.raw_text for r in refs], min(r.char_start for r in refs), max(r.char_end for r in refs)))
    for ann in analysis.suggested_annexes:
        refs = [r for r in ann.references if r.char_end > r.char_start]
        if not refs:
            continue
        r = refs[0]
        ogeler.append(_Oge(0, KAYNAK_ONERI, oneri_anahtari(r), r.paragraph_index, [], [r.raw_text],
                           r.char_start, r.char_end))
    for i, o in enumerate(ogeler, 1):
        o.no = i
        _cumleleri_cikar(analysis, o)
    return ogeler


def oneri_anahtari(ref: AnnexReference) -> tuple[int, int]:
    """Önerilen ek (``suggested_annexes``) için doğrulama anahtarı: (paragraf, atfın karakter başlangıcı)."""
    return ref.paragraph_index, ref.char_start


def soru_var_mi(analysis: PetitionAnalysis) -> bool:
    """Sınıflayıcının karar üretebileceği öğe var mı? Yoksa hiç model çağrısı yapılmaz (çoğu dilekçe)."""
    return bool(_ogeleri_topla(analysis))


# --------------------------------------------------------------------------- istem
#: İstem sürümü (yalnız raporlama için). v3c: Türkçe tanımlar, örneksiz; alan sırası no → karar → gerekçe → güven.
#: Geliştirme kümesinde 9 varyant denendi (taban v1, şema+türetilmiş dayanak, örnekli/örneksiz, sahip-çıkarma, yalın-numara
#: kuralı, gerekçe önce); örnekler 7B modeli "kendi belgesi" yönünde saptırdığı için örneksiz sürüm en iyisi çıktı.
ISTEM_SURUMU = "v3c"


def _sema(n: int) -> dict:
    """Model çıktısı bu şemaya ZORLANIR (``format``): tam ``n`` kayıt, ``karar`` yalnız üç değerden biri. Alan sırası =
    üretim sırası (karar, gerekçeden ÖNCE: ilk üretilen belirteçlerin olasılığı güven ölçüsü olarak okunur)."""
    alanlar: dict[str, Any] = {"no": {"type": "integer"},
                               "karar": {"type": "string", "enum": list(KARARLAR)},
                               "gerekce": {"type": "string"},
                               "guven": {"type": "integer"}}
    return {"type": "object",
            "properties": {"sonuclar": {"type": "array", "minItems": n, "maxItems": n, "items": {
                "type": "object", "properties": alanlar, "required": list(alanlar)}}},
            "required": ["sonuclar"]}


_GIRIS = (
    "Görev: Türk hukuk dilekçelerinden alınan cümlelerde [[ ]] içindeki ek atfının KİMİN ekine işaret ettiğini belirle.\n"
    "Kararlar:\n"
    "- bu_dilekce: yazar, KENDİ dilekçesine eklediği belgeye (delile) atıf yapıyor. Tarafsız anılan \"(Ek-3)\", "
    "\"Ek-2 ile sabittir\", \"ekte sunduğumuz Ek-1\" gibi atıflar böyledir.\n"
    "- baska_belge: [[ ]] içindeki ek, BAŞKA bir belgenin ya da BAŞKA birinin eki: bir sözleşmenin / şartnamenin / "
    "yönetmeliğin / raporun / kararın eki (\"X'in Ek-N'si\"), karşı tarafın ya da vekilinin sunduğu ek, daha önceki bir "
    "dilekçenin eki. Bu ek bu dilekçeye ait DEĞİLDİR.\n"
    "- atif_degil: belge eki değil (ek süre, ek madde, ek ücret gibi).\n"
    "Emin değilsen ve cümlede başka bir belge/kişi anılmıyorsa bu_dilekce de."
)


def _istem(ogeler: list[_Oge]) -> str:
    satirlar = [f"{o.no}) Önceki cümle: {o.onceki or '-'}\n   Cümle: {o.cumle}" for o in ogeler]
    n = len(ogeler)
    return (
        _GIRIS
        + f"\n\nSORULAR ({n} adet; her biri için TAM BİR kayıt, \"no\" soru numarasıdır):\n"
        + "\n".join(satirlar)
        + f"\n\nYanıt: {{\"sonuclar\":[{{\"no\":1,\"karar\":\"...\",\"gerekce\":\"...\",\"guven\":0}}, ...]}} — "
          f"{n} kayıt, sorulardaki sırayla. gerekce: en çok 6 sözcük. guven: 0-100 arası kendi güvenin."
    )


# --------------------------------------------------------------------------- doğrulama (dayanak şartı)
def _sayi(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.fullmatch(r"\s*%?\s*(\d{1,3}(?:[.,]\d+)?)\s*%?\s*", v)
        if m:
            return float(m.group(1).replace(",", "."))
    return None


def _tam(v: Any) -> Optional[int]:
    f = _sayi(v)
    if f is None or f != int(f):
        return None
    return int(f)


def _dogrula(o: _Oge, ham: dict, model: str) -> tuple[Optional[ReferenceVerdict], str]:
    """Tek öğe için model çıktısını doğrular. (karar | None, atılma nedeni).

    Y1b: model ``alinti`` ve ``ek_no`` üretmek ZORUNDA DEĞİL; dayanak (alıntı) KOD tarafında atfın kendi karakter
    aralığından, ``ek_no`` atfın kendi (tek) numarasından türetilir → yapay zekâ numara UYDURAMAZ. Model yine de
    ``alinti`` / ``ek_no`` verirse eski sıkı denetim aynen uygulanır (paragrafta birebir bulunmak, atfa değmek, atfın
    numaralarından biri olmak); sağlanmazsa öğenin sonucu atılır."""
    karar = ham.get("karar")
    if not isinstance(karar, str):
        return None, "karar_yok"
    karar = karar.strip().lower()
    if karar not in KARARLAR:
        return None, "karar_gecersiz"
    if o.kaynak == KAYNAK_ONERI and karar == "baska_belge":
        karar = "atif_degil"    # önerilen ek için yalnız bu_dilekce / atif_degil
    guven = _sayi(ham.get("guven"))
    if guven is None or not 0 <= guven <= 100:
        return None, "guven_gecersiz"
    ek_no = ham.get("ek_no")
    ek_no = None if ek_no is None else _tam(ek_no)
    if o.kaynak == KAYNAK_ONERI:
        ek_no = None                       # önerilen ek numarasızdır; model numara veremez
    else:
        if ham.get("ek_no") is not None and ek_no is None:
            return None, "ek_no_gecersiz"
        if ek_no is not None and ek_no not in o.numaralar:
            return None, "ek_no_celisiyor"   # yapay zekâ yeni numara uyduramaz
        if ek_no is None and len(o.numaralar) == 1:
            ek_no = o.numaralar[0]             # atfın kendi numarası (kod tarafı)
    alinti_ham = ham.get("alinti")
    if isinstance(alinti_ham, str) and alinti_ham.strip():
        # model kendi alıntısını verdi: eski sıkı dayanak denetimi
        q = _norm(_strip_quote(alinti_ham))
        if len(q) < 3 or len(q) > 400:
            return None, "alinti_uzunluk"
        konumlar = _find_all(o.para_norm, q)
        if not konumlar and not (o.onceki_norm and q in o.onceki_norm):
            return None, "alinti_bulunamadi"
        if karar == "bu_dilekce" and o.kaynak != KAYNAK_ONERI and (
                ek_no is None or not _digit_in(ek_no, q)):
            return None, "ek_no_alintida_yok" if ek_no is not None else "ek_no_yok"
        if karar == "bu_dilekce" and o.para_map is not None and konumlar:
            degiyor = False
            for pos in konumlar:
                a_ = o.para_map[pos]
                b_ = o.para_map[min(pos + len(q), len(o.para_map)) - 1] + 1
                if a_ < o.bit and b_ > o.bas:
                    degiyor = True
                    break
            if not degiyor:
                return None, "alinti_atfa_degmiyor"
        alinti = _strip_quote(alinti_ham)[:400]
    else:
        if ham.get("alinti") not in (None, ""):
            return None, "alinti_yok"          # metin olmayan alıntı
        if not o.ifade_metni:
            return None, "alinti_yok"          # atıf aralığı metne bağlanamıyor: dayanak yok
        alinti = o.ifade_metni
    if karar == "bu_dilekce" and o.kaynak != KAYNAK_ONERI and not o.numaralar:
        return None, "ek_no_yok"               # numarasız ifade "numaralı ek" sayılamaz (çok numaralı grupta ek_no None kalır)
    gerekce = ham.get("gerekce")
    gerekce = " ".join(gerekce.split())[:300] if isinstance(gerekce, str) else ""
    return ReferenceVerdict(anahtar=o.anahtar, kaynak=o.kaynak, karar=karar, ek_no=ek_no, alinti=alinti,
                            gerekce=gerekce, guven=float(guven), model=model), ""


# --------------------------------------------------------------------------- güven: log-olasılık
#: Güven kipi: "model" (modelin yazdığı sayı) · "lp" (karar belirtecinin olasılığı; yoksa model sayısı) · "min" (ikisinin
#: küçüğü). Y1b ölçümüyle seçildi.
GUVEN_KIPI = "lp"
LOGPROB_ISTE = True


def _nihai_guven(model_guven: float, lp: Optional[float], kip: Optional[str] = None) -> float:
    kip = kip or GUVEN_KIPI
    if kip == "model" or lp is None:
        return float(model_guven)
    if kip == "min":
        return float(min(model_guven, lp))
    return float(round(lp, 1))


def _uyumlu(x: str, etiket: str) -> bool:
    """``x`` (o ana kadarki değer metni) ``etiket``in başlangıcı mı (ya da etiketi kapsıyor mu)?"""
    return bool(x) and (etiket.startswith(x) or x.startswith(etiket))


def _karar_olasiliklari(logprobs: Any) -> list[dict[str, float]]:
    """Yanıttaki her ``"karar":"..."`` değeri için üç kararın olasılığı (üçü üzerinden normalize), kayıt sırasıyla.

    Etiketler ortak önek paylaşır (``bu_dilekce`` / ``baska_belge`` → ilk belirteç ``b``), bu yüzden karar, etiketlerin
    AYRIŞTIĞI ilk belirteçte okunur: o belirteçteki seçilen ve alternatif belirteçlerin olasılıkları (Ollama top_logprobs;
    dilbilgisi maskelemesi sonrası) ilgili etikete yazılır. Belirteç listesi yoksa/ayrıştırılamazsa boş liste."""
    import math

    if not isinstance(logprobs, list) or not logprobs:
        return []
    try:
        parcalar = [bytes(t.get("bytes") or str(t.get("token", "")).encode("utf-8")) for t in logprobs]
    except Exception:  # noqa: BLE001
        return []
    metin = b"".join(parcalar)
    baslar, toplam = [], 0
    for b in parcalar:
        baslar.append(toplam)
        toplam += len(b)
    sonuc: list[dict[str, float]] = []
    for m in re.finditer(rb'"karar"\s*:\s*"', metin):
        deger = m.end()
        i = next((k for k in range(len(parcalar)) if baslar[k] <= deger < baslar[k] + len(parcalar[k])), None)
        if i is None:
            continue
        kutu = {k: 0.0 for k in KARARLAR}
        onek, yol = "", 1.0
        tamam = False
        for j in range(i, min(len(logprobs), i + 8)):
            ofs = max(0, deger - baslar[j])          # belirteç tırnağı da içerebilir: değer öncesini at
            try:
                secilen = parcalar[j][ofs:].decode("utf-8", "ignore")
                p_sec = math.exp(float(logprobs[j].get("logprob", 0.0)))
                alt = []
                for a in logprobs[j].get("top_logprobs") or []:
                    ab = bytes(a.get("bytes") or str(a.get("token", "")).encode("utf-8"))
                    alt.append((ab[ofs:].decode("utf-8", "ignore"), math.exp(float(a.get("logprob", -50.0)))))
            except Exception:  # noqa: BLE001
                break
            aday = [k for k in KARARLAR if k.startswith(onek)]
            c = [k for k in aday if _uyumlu(onek + secilen, k)]
            if not c:
                break
            for metin_a, p_a in alt:
                if metin_a == secilen:
                    continue
                r = [k for k in aday if _uyumlu(onek + metin_a, k)]
                if r and not set(r) & set(c):                    # etiketlerin ayrıştığı alternatif
                    for k in r:
                        kutu[k] += yol * p_a / len(r)
            yol *= p_sec
            onek += secilen
            if len(c) == 1:
                kutu[c[0]] += yol
                tamam = True
                break
        t = sum(kutu.values())
        if tamam and t > 0:
            sonuc.append({k: v / t for k, v in kutu.items()})
    return sonuc


# --------------------------------------------------------------------------- Y1: sınıflayıcı
@dataclass
class SiniflayiciSonucu:
    verdicts: list[ReferenceVerdict] = field(default_factory=list)
    durum: str = "oge_yok"   # ok | oge_yok | ollama_yok | model_yok | zaman_asimi | bozuk_yanit | hata
    mesaj: str = ""          # kısa kullanıcı bilgisi (boşsa bildirim gerekmez)
    oge_sayisi: int = 0
    atilan: int = 0
    atilma_nedenleri: dict[str, int] = field(default_factory=dict)
    sure_sn: float = 0.0
    model: str = ""
    oge_kararlari: dict[int, str] = field(default_factory=dict)   # ölçüm için: öğe sırası → karar/atılma nedeni
    ham_guven: dict[tuple, dict] = field(default_factory=dict)    # ölçüm için: (kaynak, anahtar) → {"model":, "lp":}
    prompt_token: int = 0
    uretilen_token: int = 0


def _durum_mesaji(durum: str, model: str, sure: float) -> str:
    return {
        "ollama_yok": "Yerel yapay zekâ (Ollama) yanıt vermedi; şüpheli atıflar işaretsiz sorulacak.",
        "model_yok": f"Yapay zekâ modeli ({model}) kurulu değil; şüpheli atıflar işaretsiz sorulacak.",
        "zaman_asimi": f"Yapay zekâ ön işaretlemesi {int(sure)} sn içinde bitmedi; şüpheli atıflar işaretsiz sorulacak.",
        "bozuk_yanit": "Yapay zekâ yanıtı okunamadı; şüpheli atıflar işaretsiz sorulacak.",
        "hata": "Yapay zekâ ön işaretlemesi yapılamadı; şüpheli atıflar işaretsiz sorulacak.",
    }.get(durum, "")


def _zaman_asimi_mi(exc: Exception) -> bool:
    m = str(exc).lower()
    return "timed out" in m or "timeout" in m or "zaman aşımı" in m


def classify_references_ex(analysis: PetitionAnalysis, *, client: Any = None, model: Optional[str] = None,
                           timeout_s: float = TOPLAM_SURE_SN) -> SiniflayiciSonucu:
    """Şüpheli + aday atıfları (ve önerilen ekleri) sınıflar. Öğe yoksa model ÇAĞRILMAZ. Her hata durumunda boş
    ``verdicts`` (A yolu) ve kısa ``mesaj`` döner; istisna fırlatmaz."""
    client = client or ollama_client
    model = (model or VARSAYILAN_MODEL).strip() or VARSAYILAN_MODEL
    sonuc = SiniflayiciSonucu(model=model)
    try:
        ogeler = _ogeleri_topla(analysis)
    except Exception:  # noqa: BLE001 — öğe toplanamasa da akış sürmeli
        log.exception("Yapay zekâ sınıflayıcı öğeleri toplanamadı")
        sonuc.durum, sonuc.mesaj = "hata", _durum_mesaji("hata", model, 0)
        return sonuc
    if not ogeler:
        return sonuc
    sonuc.oge_sayisi = len(ogeler)
    fazla = ogeler[EN_COK_OGE:]
    ogeler = ogeler[:EN_COK_OGE]
    baslangic = time.monotonic()
    try:
        if hasattr(client, "is_available") and not client.is_available():
            sonuc.durum = "ollama_yok"
        elif hasattr(client, "model_available") and not client.model_available(model):
            sonuc.durum = "model_yok"
    except Exception:  # noqa: BLE001
        sonuc.durum = "ollama_yok"
    if sonuc.durum in ("ollama_yok", "model_yok"):
        sonuc.sure_sn = time.monotonic() - baslangic
        sonuc.mesaj = _durum_mesaji(sonuc.durum, model, timeout_s)
        log.info("Yapay zekâ sınıflayıcı atlandı (%s)", sonuc.durum)
        return sonuc
    kalan = timeout_s - (time.monotonic() - baslangic)
    if kalan <= 1.0:
        sonuc.durum, sonuc.mesaj = "zaman_asimi", _durum_mesaji("zaman_asimi", model, timeout_s)
        return sonuc
    ayrinti: dict = {}
    try:
        yanit = client.generate_json(_istem(ogeler), model=model, system=_SYSTEM, temperature=0.0, timeout=kalan,
                                     seed=SEED, num_predict=min(1200, 60 * len(ogeler) + 60), json_schema=_sema(len(ogeler)),
                                     logprobs=LOGPROB_ISTE, ayrinti=ayrinti)
    except ollama_client.OllamaUnavailableError as exc:
        sonuc.durum = "zaman_asimi" if _zaman_asimi_mi(exc) else "ollama_yok"
        sonuc.mesaj = _durum_mesaji(sonuc.durum, model, timeout_s)
        log.info("Yapay zekâ sınıflayıcı yanıtsız (%s)", sonuc.durum)
        sonuc.sure_sn = time.monotonic() - baslangic
        return sonuc
    except ValueError:
        sonuc.durum, sonuc.mesaj = "bozuk_yanit", _durum_mesaji("bozuk_yanit", model, timeout_s)
        sonuc.sure_sn = time.monotonic() - baslangic
        log.info("Yapay zekâ sınıflayıcı yanıtı JSON değil")
        return sonuc
    except Exception:  # noqa: BLE001 — sınıflayıcı hiçbir koşulda analizi düşürmemeli
        log.exception("Yapay zekâ sınıflayıcı beklenmedik hata verdi")
        sonuc.durum, sonuc.mesaj = "hata", _durum_mesaji("hata", model, timeout_s)
        sonuc.sure_sn = time.monotonic() - baslangic
        return sonuc
    sonuc.sure_sn = time.monotonic() - baslangic
    if time.monotonic() - baslangic > timeout_s:
        sonuc.durum, sonuc.mesaj = "zaman_asimi", _durum_mesaji("zaman_asimi", model, timeout_s)
        return sonuc
    liste = yanit.get("sonuclar") if isinstance(yanit, dict) else None
    if not isinstance(liste, list):
        sonuc.durum, sonuc.mesaj = "bozuk_yanit", _durum_mesaji("bozuk_yanit", model, timeout_s)
        return sonuc
    by_no: dict[int, dict] = {}
    for h in liste:
        if isinstance(h, dict):
            n = _tam(h.get("no"))
            if n is not None and n not in by_no:
                by_no[n] = h
    if len(ogeler) == 1 and len(by_no) == 1 and ogeler[0].no not in by_no:
        by_no = {ogeler[0].no: next(iter(by_no.values()))}   # tek öğe/tek kayıt: model "no" alanını şaşırdıysa eşle
    sonuc.prompt_token = int(ayrinti.get("prompt_eval_count") or 0)
    sonuc.uretilen_token = int(ayrinti.get("eval_count") or 0)
    lp_liste = _karar_olasiliklari(ayrinti.get("logprobs")) if LOGPROB_ISTE else []
    lp_kayit: dict[int, dict[str, float]] = {}
    if lp_liste and len(lp_liste) == len(liste):          # kayıt sırası = olasılık sırası (aksi halde kullanılmaz)
        for h, ol in zip(liste, lp_liste):
            n = _tam(h.get("no")) if isinstance(h, dict) else None
            if n is not None and n not in lp_kayit:
                lp_kayit[n] = ol
    nedenler: dict[str, int] = {}
    for o in ogeler:
        h = by_no.get(o.no)
        if h is None:
            neden, v = "yanit_yok", None
        else:
            v, neden = _dogrula(o, h, model)
            if v is not None:
                ol = lp_kayit.get(o.no)
                lp = 100.0 * ol[v.karar] if ol and v.karar in ol else None
                if o.kaynak == KAYNAK_ONERI and v.karar == "atif_degil" and ol:
                    lp = 100.0 * (ol.get("atif_degil", 0.0) + ol.get("baska_belge", 0.0))   # baska_belge → atif_degil
                sonuc.ham_guven[(o.kaynak, o.anahtar)] = {"model": v.guven, "lp": lp, "olas": ol}
                v.guven = _nihai_guven(v.guven, lp)
        if v is None:
            nedenler[neden] = nedenler.get(neden, 0) + 1
            sonuc.oge_kararlari[o.no] = "atildi:" + neden
        else:
            sonuc.verdicts.append(v)
            sonuc.oge_kararlari[o.no] = v.karar
    if fazla:
        nedenler["en_cok_oge_asildi"] = len(fazla)
    sonuc.atilma_nedenleri = nedenler
    sonuc.atilan = sum(nedenler.values())
    sonuc.durum = "ok"
    log.info("Yapay zekâ sınıflayıcı: %d öğe, %d karar, %d atıldı, %.1f sn [%s]",
             sonuc.oge_sayisi, len(sonuc.verdicts), sonuc.atilan, sonuc.sure_sn, model)
    return sonuc


def classify_references(analysis: PetitionAnalysis, *, client: Any = None, model: Optional[str] = None,
                        timeout_s: float = TOPLAM_SURE_SN) -> list[ReferenceVerdict]:
    """``classify_references_ex(...).verdicts``: dayanağı doğrulanmış kararlar; her hatada boş liste (A yolu)."""
    return classify_references_ex(analysis, client=client, model=model, timeout_s=timeout_s).verdicts


# --------------------------------------------------------------------------- Y4: dilekçe türü model yedeği
def dilekce_turu_yz(paras: list[str], *, client: Any = None, model: Optional[str] = None,
                    timeout_s: float = TOPLAM_SURE_SN) -> Optional[str]:
    """Kural yolu türü bulamadığında: ilk ~15 boş olmayan paragrafın (başlık) satırları modele verilir; izinli
    türlerden biri ya da None ("bilinmiyor", izinli küme dışı cevap, güven < ``TUR_EN_AZ_GUVEN``, hata)."""
    from src.parsers.petition_analyzer import PETITION_TYPES, PTYPE_SCAN_PARAS

    client = client or ollama_client
    model = (model or VARSAYILAN_MODEL).strip() or VARSAYILAN_MODEL
    satirlar = [" ".join(p.split())[:200] for p in paras if p.strip()][:PTYPE_SCAN_PARAS]
    if not satirlar:
        return None
    istem = (
        "Aşağıda bir dilekçenin ilk satırları var. Dilekçenin türünü belirle. İzinli türler: "
        "dava (dava dilekçesi), cevap (cevap dilekçesi), cevaba_cevap (replik / cevaba cevap), ikinci_cevap (düplik), "
        "beyan (beyan dilekçesi), istinaf, temyiz, itiraz, bilirkisi_itiraz (bilirkişi raporuna itiraz). "
        "Başlıktan anlaşılamıyorsa \"bilinmiyor\" yaz; tahmin yürütme.\n\nSATIRLAR:\n"
        + "\n".join(f"- {s}" for s in satirlar)
        + '\n\nYanıt biçimi: {"tur":"dava","gerekce":"...","guven":80}'
    )
    try:
        if hasattr(client, "is_available") and not client.is_available():
            return None
        yanit = client.generate_json(istem, model=model, system=_SYSTEM, temperature=0.0, timeout=timeout_s,
                                     seed=SEED, num_predict=160)
    except (ollama_client.OllamaUnavailableError, ValueError):
        return None
    except Exception:  # noqa: BLE001
        log.exception("Dilekçe türü model yedeği hata verdi")
        return None
    tur = yanit.get("tur") if isinstance(yanit, dict) else None
    guven = _sayi(yanit.get("guven")) if isinstance(yanit, dict) else None
    if not isinstance(tur, str) or tur.strip().lower() not in PETITION_TYPES:
        return None          # "bilinmiyor" ya da izinli küme dışı: atılır
    if guven is None or guven < TUR_EN_AZ_GUVEN:
        return None
    return tur.strip().lower()


# --------------------------------------------------------------------------- Y3/Y5: mod uygulama
def verdict_index(verdicts: Iterable[ReferenceVerdict]) -> dict[tuple[str, tuple[int, int]], ReferenceVerdict]:
    """(kaynak, anahtar) → karar. Pencereler ve MCP özeti bununla arar."""
    return {(v.kaynak, tuple(v.anahtar)): v for v in verdicts}


def verdict_for_suggestion(analysis: PetitionAnalysis, annex) -> Optional[ReferenceVerdict]:
    """Önerilen ek (``suggested_annexes``) için karar (Y6 arka uç); yoksa None."""
    refs = [r for r in annex.references if r.char_end > r.char_start]
    if not refs:
        return None
    return verdict_index(analysis.reference_verdicts).get((KAYNAK_ONERI, oneri_anahtari(refs[0])))


def onerilen_dahil(v: ReferenceVerdict) -> bool:
    """Karar 'bu dilekçenin eki' mi? (aday penceresi: işaretli; şüpheli penceresi: işaretsiz)"""
    return v.karar == "bu_dilekce"


@dataclass(frozen=True)
class ModPlani:
    mod: str
    esik: float
    onayla: frozenset      # C: onaysız "bu dilekçenin eki" sayılacak anahtarlar (şüpheli + aday)
    cozulen: frozenset     # C: eşik üstü baska_belge/atif_degil → bir daha sorulmayacak anahtarlar
    onceden_isaretli: frozenset   # B/C: sorulacak öğelerden yapay zekâ "bu dilekçenin eki" diyenler


def plan_mode(verdicts: Iterable[ReferenceVerdict], mod: str = "B", esik: float = 90.0) -> ModPlani:
    """Saf fonksiyon: kararlar + mod + eşik → anahtar kümeleri. Numara düzeltmesi HİÇBİR modda burada yok.

    A: hiçbir şey (kararlar yok sayılır). B: yalnız ön-işaret. C: ``guven >= esik`` bu_dilekce → ``onayla``;
    ``guven >= esik`` baska_belge/atif_degil → ``cozulen``; eşik altı B gibi. Önerilen ekler (kaynak "oneri") mod
    kümelerine girmez (masaüstü öneri penceresi Ek Önerme işidir)."""
    mod = (mod or "B").upper()
    if mod not in MODLAR:
        mod = "B"
    onayla, cozulen, isaretli = set(), set(), set()
    if mod != "A":
        for v in verdicts:
            if v.kaynak == KAYNAK_ONERI:
                continue
            k = tuple(v.anahtar)
            if mod == "C" and v.guven >= esik:
                (onayla if v.karar == "bu_dilekce" else cozulen).add(k)
            elif v.karar == "bu_dilekce":
                isaretli.add(k)
    return ModPlani(mod, float(esik), frozenset(onayla), frozenset(cozulen), frozenset(isaretli))


def soru_listelerini_suz(analysis: PetitionAnalysis, cozulen: Iterable[tuple[int, int]]) -> None:
    """Çözülen (sorulmayacak) şüpheli/aday atıfları soru listelerinden çıkarır (yerinde)."""
    from src.parsers.petition_analyzer import candidate_key, foreign_key

    cozulen = set(cozulen)
    if not cozulen:
        return
    analysis.foreign_references = [r for r in analysis.foreign_references
                                   if foreign_key(analysis, r) not in cozulen]
    analysis.candidate_references = [r for r in analysis.candidate_references
                                     if candidate_key(analysis, r) not in cozulen]


def apply_mode(analysis: PetitionAnalysis, verdicts: list[ReferenceVerdict], mode: str = "B", esik: float = 90.0, *,
               reanalyze: Optional[Callable[[set], PetitionAnalysis]] = None, numbered_only: bool = True,
               avukat_onerileri_kabul: bool = False) -> PetitionAnalysis:
    """Saf: analiz + kararlar → mod uygulanmış analiz (Y5 ölçümü için).

    * A: analiz aynen döner (kararlar eklenmez).
    * B: ``reference_verdicts`` eklenir; sorular aynı kalır. ``avukat_onerileri_kabul=True`` iken avukat yapay zekânın
      tüm "bu dilekçenin eki" önerilerini onaylıyor sayılır (ölçüm benzetimi).
    * C: eşik üstü "bu dilekçenin eki" kararları onaysız eklenir, eşik üstü "başka belge / atıf değil" soru listelerinden
      çıkar, eşik altı B gibi kalır.
    Yeniden analiz ``reanalyze(anahtar_kümesi)`` ile yapılır; verilmezse paragraflar üzerinden (tablo içeriği olmadan)
    ``analyze_paragraphs`` çağrılır. Numara düzeltmesi/``proposed_fix`` hiçbir zaman uygulanmaz, yalnız hesaplanır."""
    plan = plan_mode(verdicts, mode, esik)
    if plan.mod == "A":
        return analysis
    kabul = set(plan.onayla)
    if avukat_onerileri_kabul:
        kabul |= set(plan.onceden_isaretli)
    out = analysis
    if kabul:
        if reanalyze is None:
            from src.parsers import petition_analyzer as pa

            def reanalyze(keys: set) -> PetitionAnalysis:   # noqa: E306
                return pa.analyze_paragraphs(list(analysis.paragraphs), analysis.source_path, analysis.file_type,
                                             analysis.has_evidence_table, use_llm=False, numbered_only=numbered_only,
                                             include_foreign=set(keys), petition_type_hint=analysis.petition_type)
        out = reanalyze(kabul)
    out = out.model_copy(update={"reference_verdicts": list(verdicts)})
    soru_listelerini_suz(out, plan.cozulen)
    return out


# --------------------------------------------------------------------------- Y3: günlük (yalnız sayı)
def sayilari_gunlukle(kaynak: str, sorulan: Iterable[tuple[tuple[int, int], bool]],
                      verdicts: Iterable[ReferenceVerdict]) -> tuple[int, int, int]:
    """Avukatın yapay zekâ önerisini değiştirdiği öğe sayısı: (öneri, kabul, değiştirilen). Yerel günlüğe YALNIZ SAYI
    yazılır (metin, ad, numara yok). ``sorulan``: (anahtar, avukat "bu dilekçenin eki" dedi mi)."""
    idx = verdict_index(verdicts)
    oneri = kabul = degisen = 0
    for anahtar, kullanici_dahil in sorulan:
        v = idx.get((kaynak, tuple(anahtar)))
        if v is None:
            continue
        oneri += 1
        if onerilen_dahil(v) == bool(kullanici_dahil):
            kabul += 1
        else:
            degisen += 1
    log.info("Yapay zekâ önerisi (yalnız sayı): kaynak=%s öneri=%d kabul=%d değiştirilen=%d",
             kaynak, oneri, kabul, degisen)
    return oneri, kabul, degisen
