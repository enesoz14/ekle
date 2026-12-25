"""Günlük DOSYASINDA belge, dilekçe, klasör ve kişi adı bulunmasın (ekrandaki "Ayrıntılar" akışı gerçek adları gösterir).

- ``*_kaydet(ad)``: ad görüldüğü anda kaydedilir; dosyaya ``[belge-7.pdf]`` gibi değişmez bir etiketle yazılır.
- ``gizli(metin)``: belge içeriği ya da model yanıtı; dosyada ``[metin: 23 karakter]`` olur, ekranda metin görünür.
- ``maskele(satir)``: biçimlenmiş satırın tamamından kayıtlı adları, mutlak yolları ve belge adlarını temizler.

Qt'siz ve bağımlılıksız; iş parçacığı güvenli.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import unicodedata
from collections import OrderedDict
from pathlib import Path

EN_COK_AD = 5000          # dolunca en eski ad düşer
EN_KISA_GOVDE = 4         # uzantısız gövde bundan kısaysa tek başına aranmaz

_BELGE_UZANTILARI = "pdf|docx|doc|udf|odt|rtf|jpg|jpeg|png|tif|tiff|eml|msg|zip|rar|xlsx|pptx|heic|txt"
_PROGRAM_ADLARI = {"ekle.log", "latest.json", "perf.json", "ekle_oturum.json", "ayarlar.json",
                   "ucuncu_taraf_lisanslari.txt", "surum_notu.txt", "requirements.txt"}
# Kimlik taşımayan, program iletilerinde de geçen sözcükler: tek başına (yol dışında) aranmaz.
_GENEL_GOVDELER = {"belge", "dosya", "dilekçe", "klasör", "metin", "sayfa", "ekle", "logs", "word", "desktop",
                   "src", "tests", "extracted"}

_ETIKET = r"\[(?:belge|dilekçe|klasör)-\d+(?:\.\w+)?\]"
_KORUNAN = r"\[(?:belge|dilekçe|klasör|dosya|yol|metin)[^\[\]\n]*\]"
_AD_KARAKTERI = r"[^\s\\/:*?\"<>|\[\],;={}“”]"
_DOSYA_ADI = re.compile(
    rf"(?P<koru>{_KORUNAN})|(?P<ad>{_AD_KARAKTERI}*(?!\.){_AD_KARAKTERI}\.(?P<uz>{_BELGE_UZANTILARI})(?!\w))", re.I)
_PROGRAM_EKI = re.compile(r"(?:_(?:guncel|numara_duzeltilmis|duz|\d+))+\.\w+$")

_YOL_BASI = re.compile(
    r"(?<![A-Za-z])[A-Za-z]:(?=[\\/])"
    r"|(?<![\w\\:])\\{2,4}(?=[^\\\s\"']+\\)"
    r"|(?:(?<![\w.\]/\\:])|(?<=file://))(?:~|/(?:Users|Volumes|home|private|var|tmp|opt|Applications|Library|mnt))(?=/)")
_YOL_SONU = re.compile(r"[\"<>|*?\n\r\t“”]|:(?![\\/])| — | -> | → |\)(?=:)")
_YOL_ICI_SON = re.compile(rf"\.(?:{_BELGE_UZANTILARI}|jsonl|json|log|db|tmp|py|exe|dll)(?![\w\\/.])", re.I)

# Model/kitaplık istisnalarında geçen değerler (hata izi dahil).
_DEGERLER = (
    (re.compile(r"input_value=.*?, input_type=", re.S), "input_value=[metin], input_type="),
    (re.compile(r"(invalid literal for int\(\) with base \d+: |could not convert string to float: |KeyError: )"
                r"(?!'[a-z_]{1,30}'\s*$)(?:'[^\n]*'|\"[^\n]*\")", re.M), r"\1[metin]"),
)

_kilit = threading.RLock()
_adlar: "OrderedDict[str, tuple[str, str]]" = OrderedDict()   # katlanmış ad → (etiket, katlanmış gövde)
_sayac = {"belge": 0, "dilekçe": 0, "klasör": 0}
# Aranan metin → (etiket, sahibi olan ad, dizin sözcüğü). Dizin: satırda o sözcük yoksa desen hiç aranmaz.
_desenler: dict[str, tuple[str, str, str]] = {}
_dizin: dict[str, set[str]] = {}
_SOZCUK = re.compile(r"[^\W_]+")
_I_HARFLERI = str.maketrans("İIı", "iii")


class gizli(str):
    """Belge içeriği / model yanıtı: ekranda kendisi, günlük dosyasında yalnız uzunluğu görünür."""

    def __new__(cls, metin: object, gunlukte: str | None = None):
        kendisi = super().__new__(cls, str(metin))
        kendisi.gunlukte = f"[metin: {len(kendisi)} karakter]" if gunlukte is None else gunlukte
        return kendisi


def gizli_hata(exc: BaseException) -> str:
    """İstisna metni: işletim sistemi ve yapay zekâ bağlantı hataları kalır (adlar/yollar ayrıca maskelenir),
    belge içeriği taşıyabilecek diğerlerinin dosyaya yalnız türü ve uzunluğu yazılır."""
    tur = type(exc).__name__
    if isinstance(exc, OSError) or tur.startswith("Ollama"):
        return str(exc)
    return gizli(exc, f"{tur} [metin: {len(str(exc))} karakter]")


def _duzle(s: str) -> str:
    return unicodedata.normalize("NFC", s).replace("\u00a0", " ")


def _katla(s: str) -> str:
    """Türkçe I/İ/ı/i ayrımı gözetmeyen, uzunluğu koruyan küçültme."""
    return s.translate(_I_HARFLERI).lower()


def _kaydet(tur: str, ad: object, dosya: bool) -> str:
    metin = _duzle(str(ad or "")).strip().rstrip(". ")
    anahtar = _katla(metin)
    if not anahtar or anahtar in _PROGRAM_ADLARI:
        return metin
    with _kilit:
        if anahtar in _adlar:
            _adlar.move_to_end(anahtar)
            return _adlar[anahtar][0]
        _sayac[tur] += 1
        uzanti = ""
        govde = anahtar
        if dosya:
            m = re.fullmatch(rf"(.*)\.({_BELGE_UZANTILARI}|p7s)", anahtar, re.S)
            if m:
                govde, uzanti = m.group(1), "." + m.group(2)
        etiket = f"[{tur}-{_sayac[tur]}{uzanti}]"
        _adlar[anahtar] = (etiket, govde)
        if (len(anahtar) >= EN_KISA_GOVDE or anahtar != govde) and anahtar not in _GENEL_GOVDELER:
            _desen_ekle(anahtar, etiket, anahtar)        # tam ad (uzantılıysa kısa da olsa)
        if govde != anahtar and len(govde) >= EN_KISA_GOVDE and govde not in _GENEL_GOVDELER:
            _desen_ekle(govde, re.sub(r"\.\w+\]$", "]", etiket), anahtar)
        while len(_adlar) > EN_COK_AD:
            eski, (_, eski_govde) = _adlar.popitem(last=False)
            for desen in (eski, eski_govde):
                if desen in _desenler and _desenler[desen][1] == eski:
                    _dizin[_desenler.pop(desen)[2]].discard(desen)
        return etiket


def _desen_ekle(desen: str, etiket: str, sahip: str) -> None:
    if desen in _desenler:
        return
    # Desenin en az desenli sözcüğü seçilir; sözcük sınırı arandığından satırda aynen bulunmak zorundadır.
    sozcuk = min(_SOZCUK.findall(desen) or [""], key=lambda s: len(_dizin.get(s, ())))
    _desenler[desen] = (etiket, sahip, sozcuk)
    _dizin.setdefault(sozcuk, set()).add(desen)


def belge_adi_kaydet(ad: object) -> str:
    return _kaydet("belge", ad, True)


def dilekce_adi_kaydet(ad: object) -> str:
    return _kaydet("dilekçe", ad, True)


def klasor_kaydet(yol: object) -> str:
    """Klasör yolunun (ya da adının) son parçasını kaydeder."""
    parcalar = [p for p in re.split(r"[\\/]+", str(yol or "")) if p and not p.endswith(":")]
    return _kaydet("klasör", parcalar[-1], False) if parcalar else ""


def sifirla() -> None:
    """Testler için: kayıtlı adları unutur."""
    with _kilit:
        _adlar.clear()
        _desenler.clear()
        _dizin.clear()
        for tur in _sayac:
            _sayac[tur] = 0


def etiket_ara(deger: object) -> str | None:
    """Değerin tamamı kayıtlı bir adsa etiketi (kısa adlar yalnız böyle yakalanır)."""
    if not isinstance(deger, str) or len(deger) > 300:
        return None
    with _kilit:
        kayit = _adlar.get(_katla(_duzle(deger)))
    return kayit[0] if kayit else None


def _adaylar(katli: str) -> list[tuple[str, str]]:
    """Satırda geçebilecek desenler, uzundan kısaya."""
    with _kilit:
        secilen = set(_dizin.get("", ()))
        for sozcuk in set(_SOZCUK.findall(katli)):
            secilen.update(_dizin.get(sozcuk, ()))
        return sorted(((d, _desenler[d][0]) for d in secilen), key=lambda d: len(d[0]), reverse=True)


def _adlari_degistir(satir: str) -> str:
    katli = _katla(satir)
    yer: dict[str, str] = {}                     # etiket → tek karakterlik yer tutucu (desenler içine girmesin)
    for desen, etiket in _adaylar(katli):
        i = katli.find(desen)
        while i >= 0:
            j = i + len(desen)
            if (i == 0 or not katli[i - 1].isalnum()) and (j == len(katli) or not katli[j].isalnum()):
                c = yer.setdefault(etiket, chr(0xE000 + len(yer)))
                satir = satir[:i] + c + satir[j:]
                katli = katli[:i] + c + katli[j:]
            i = katli.find(desen, i + 1)
    for etiket, c in yer.items():
        satir = satir.replace(c, etiket)
    return satir


def _program_kokleri() -> list[re.Pattern]:
    kokler = {str(Path(__file__).resolve().parents[1]), sys.prefix, sys.base_prefix, getattr(sys, "_MEIPASS", "")}
    if getattr(sys, "frozen", False):
        kokler.add(os.path.dirname(sys.executable))
    ayrac = r"(?:\\\\|\\|/)"
    alt = r"(?=(?:src|tests|tools|scripts|packaging|\.venv|_internal|Lib|lib|DLLs)[\\/])"
    desenler = [re.compile(ayrac.join(re.escape(p) for p in re.split(r"[\\/]", _duzle(k).rstrip("\\/")))
                           + ayrac + alt, re.I)
                for k in sorted(kokler, key=len, reverse=True) if len(k) > 3]
    # Kurulu Python kitaplıkları: kök nerede olursa olsun "site-packages" sonrası kalır.
    desenler.append(re.compile(r"(?:(?<![A-Za-z])[A-Za-z]:|(?<![\w.])/)[^\"'\n:]*?[\\/](?=site-packages[\\/])"))
    return desenler


_KOKLER = _program_kokleri()


def _kullanici_deseni() -> re.Pattern | None:
    adlar = {os.environ.get("USERNAME", ""), os.environ.get("USER", "")}
    try:
        adlar.add(Path.home().name)
    except (OSError, RuntimeError):
        pass
    adlar = sorted((_duzle(a) for a in adlar if len(a) >= 3), key=len, reverse=True)
    if not adlar:
        return None
    return re.compile(r"(?<![^\W_])(?:" + "|".join(map(re.escape, adlar)) + r")(?![^\W_])", re.I)


_KULLANICI = _kullanici_deseni()


def _yol_sonu(s: str, bas: int) -> int:
    tirnak = s[bas - 1] if bas else ""
    if tirnak and tirnak in "'\"“":
        kapanis = re.compile(("”" if tirnak == "“" else tirnak) + r"(?!\w)").search(s, bas)
        if kapanis:
            return kapanis.start()
    m = _YOL_SONU.search(s, bas + 2)
    son = m.start() if m else len(s)
    parca = s[bas:son]
    etiket = re.search(_ETIKET + r"(?![\\/\w])", parca)
    if etiket:
        return bas + etiket.end()
    for uz in _YOL_ICI_SON.finditer(parca):
        if not re.search(r"[\\/]", parca[uz.end():]):
            return bas + uz.end()
    return bas + len(parca.rstrip(" .,;)"))


def _yollari_degistir(s: str) -> str:
    parcalar, i = [], 0
    while True:
        m = _YOL_BASI.search(s, i)
        if not m:
            break
        son = max(_yol_sonu(s, m.start()), m.end())
        ad = re.split(r"[\\/]+", s[m.start():son].rstrip("\\/"))[-1]
        uz = re.search(rf"\.(?:{_BELGE_UZANTILARI})$", ad, re.I)
        if re.fullmatch(_ETIKET, ad) or ad.lower() in _PROGRAM_ADLARI:
            yeni = "[yol]\\" + ad
        else:
            yeni = f"[yol{uz.group(0).lower()}]" if uz else "[yol]"
        parcalar.append(s[i:m.start()] + yeni)
        i = son
    return "".join(parcalar) + s[i:]


def _dosya_adi_degistir(m: re.Match) -> str:
    if m.group("koru"):
        return m.group("koru")
    ad = m.group("ad")
    bas = ad[:len(ad) - len(ad.lstrip("('’"))]
    ad = ad[len(bas):]
    etiketten_sonra = m.start() > 0 and m.string[m.start() - 1] == "]"
    if ad.lower() in _PROGRAM_ADLARI or (etiketten_sonra and _PROGRAM_EKI.fullmatch(ad)) or ad.startswith("."):
        return bas + ad
    return f"{bas}[dosya.{m.group('uz').lower()}]"


def maskele(satir: str) -> str:
    """Biçimlenmiş günlük satırından (hata izi dahil) adları, yolları ve kullanıcı adını temizler."""
    s = _duzle(satir).replace("\\xa0", " ").replace("\\u00a0", " ").replace("\\'", "'")
    for desen, yeni in _DEGERLER:
        s = desen.sub(yeni, s)
    for kok in _KOKLER:
        s = kok.sub("", s)
    s = _adlari_degistir(s)
    s = _yollari_degistir(s)
    if _KULLANICI:
        s = _KULLANICI.sub("[kullanıcı]", s)
    return _DOSYA_ADI.sub(_dosya_adi_degistir, s)
